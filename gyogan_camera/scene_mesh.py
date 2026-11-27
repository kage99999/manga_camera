"""Copy-on-write for manually registered meshes. Never split IDs in a handler."""
import bpy
import uuid

WARNING = '魚眼データを別シーンと共有中です。コピー先で専用化してください'
ALIAS = 'gyogan_original_mesh_name'
COLLECTION_ALIAS = 'gyogan_original_collection_name'


def collisions(scene):
    if len(bpy.data.scenes) < 2 or not scene.gyogan.targets:
        return {}
    family = scene.gyogan.cache_family
    others = [s.gyogan for s in bpy.data.scenes if s != scene and s.gyogan.targets
              and (not family or not s.gyogan.cache_family or s.gyogan.cache_family == family)]
    if not others:
        return {}
    tokens = {t.token for t in scene.gyogan.targets}
    return {t.token: t for settings in others for t in settings.targets if t.token in tokens}


def begin_cache(settings):
    # A native scene copy inherits this fast-path key. Legacy caches with no
    # key must still compare individual tokens until explicitly separated.
    if not settings.targets and not settings.cache_family:
        settings.cache_family = uuid.uuid4().hex


def locked(scene):
    return bool(collisions(scene))


def check(scene):
    if locked(scene):
        raise ValueError(WARNING)


def _walk(node, path=()):
    path = path + (node.collection,)
    yield path, node
    for child in node.children:
        yield from _walk(child, path)


def _layer_state(scene):
    flags = ('exclude', 'hide_viewport', 'holdout', 'indirect_only')
    result = []
    for layer in scene.view_layers:
        tree = [(path, tuple(getattr(node, p) for p in flags),
                 node == layer.active_layer_collection) for path, node in _walk(layer.layer_collection)]
        bases = [(o, o.hide_get(view_layer=layer), o.select_get(view_layer=layer)) for o in layer.objects]
        result.append((layer, tree, bases, layer.objects.active))

    def restore(collections, objects):
        for layer, tree, bases, active in result:
            nodes = dict(_walk(layer.layer_collection))
            for path, values, selected in tree:
                node = nodes.get(tuple(collections.get(c, c) for c in path))
                if node:
                    for p, value in zip(flags, values):
                        if getattr(node, p) != value:
                            setattr(node, p, value)
                    if selected:
                        layer.active_layer_collection = node
            for source, hidden, selected in bases:
                obj = objects.get(source, source)
                if obj.name in layer.objects:
                    if obj.hide_get(view_layer=layer) != hidden:
                        obj.hide_set(hidden, view_layer=layer)
                    if obj.select_get(view_layer=layer) != selected:
                        obj.select_set(selected, view_layer=layer)
            if active and objects.get(active, active).name in layer.objects:
                layer.objects.active = objects.get(active, active)
    return restore


def separate(scene, extra=(), *, discard=False):
    from . import OWNER, cleanup_generated, find_modifier, presets, restore_visibility, targets
    s = scene.gyogan
    if (not scene.is_editable or bpy.context.mode != 'OBJECT' or
            scene.as_pointer() in targets._rendering or scene.gyogan_dolly.active):
        raise ValueError('レンダー・魚眼ドリーを停止し、編集可能なオブジェクトモードで実行してください')
    conflicts = collisions(scene)
    inherited = [t for t in s.targets if t.token in conflicts]
    if any(not t.source or (t.kind != 'MESH' and not discard) for t in inherited):
        raise ValueError('人物・カーブ・参照切れを含むコピーは専用化できません。元シーンは変更していません')
    rigs = [t for t in inherited if t.kind == 'ARMATURE']
    for t in rigs:
        affected = [t.source, t.output_rig, t.calculator] + [o for r in t.outputs for o in (r.source, r.output)]
        if any(not o or tuple(o.users_scene) != (scene,) or not o.is_editable for o in affected):
            raise ValueError('共有された人物リグは解除できません。元シーンは変更していません')
    sources = {t.source for t in inherited if t.kind != 'ARMATURE'} | set(extra)
    if not sources and not inherited:
        return {}
    # Scene drivers are authoritative even for older files without scene IDs.
    owner_scenes = set()
    for t in inherited:
        anim = t.node_group.animation_data if t.node_group else None
        owners = {v.targets[0].id for f in anim.drivers for v in f.driver.variables
                  if isinstance(v.targets[0].id, bpy.types.Scene)} if anim else set()
        if len(owners) != 1 or scene in owners:
            raise ValueError('元シーンではなく、コピー先のシーンで専用化してください')
        owner_scenes.update(owners)
    if len(owner_scenes) > 1:
        raise ValueError('複数のコピー元が混在するため自動分離できません')
    for obj in sources:
        if ((obj.type != 'MESH' and not (discard and obj.type == 'CURVE' and len(obj.users_scene) == 1))
                or obj.library or obj.override_library or obj.data.library or obj.name not in scene.objects):
            raise ValueError('このシーンのローカルメッシュだけを専用化できます')
    shared = {o for o in sources if len(o.users_scene) > 1}
    if any(t.source in shared and t.token not in conflicts for t in s.targets):
        raise ValueError('登録元のOBJです。共有先のシーンでメッシュを専用化してください')
    root = scene.collection
    tree = {root, *root.children_recursive}
    foreign = {c for other in bpy.data.scenes if other != scene for c in other.collection.children_recursive}
    affected = {c for o in shared for c in o.users_collection if c in tree}
    branches = {c for c in tree if c in affected or any(ch in affected for ch in c.children_recursive)}
    cloned = branches & foreign
    if any(not c.is_editable or c.override_library for c in branches):
        raise ValueError('リンク・オーバーライドのコレクションは変更しません')
    if any(o.instance_collection in branches for o in bpy.data.objects if o.instance_collection):
        raise ValueError('インスタンスで参照されているコレクションは専用化できません')
    if cloned and any(not isinstance(user, (bpy.types.Collection, bpy.types.Scene))
                      for refs in bpy.data.user_map(subset=cloned).values() for user in refs):
        raise ValueError('外部から参照されているコレクションは専用化できません')
    # A local shell would otherwise silently break child, driver or constraint references.
    users = bpy.data.user_map(subset=shared) if shared else {}
    for obj in shared:
        for user in users.get(obj, ()):
            if isinstance(user, (bpy.types.Collection, bpy.types.Scene)) or user.get(OWNER):
                continue
            if isinstance(user, bpy.types.Object) and user.parent == obj and user in shared:
                continue
            raise ValueError(f'{obj.name} は {user.name} から参照されています。自動分離を中止しました')
    cache = {t.source: t for t in inherited if t.kind != 'ARMATURE'}
    for other in bpy.data.scenes:
        if other == scene:
            continue
        for t in other.gyogan.targets:
            if t.kind == 'ARMATURE' and any(r.source in shared for r in t.outputs):
                raise ValueError('別シーンの人物魚眼で使用中のメッシュは分離できません')
            if t.kind == 'MESH' and t.source in shared:
                cache.setdefault(t.source, t)
    for obj, t in cache.items():
        if not t.node_group or not any(m.type == 'NODES' and m.node_group == t.node_group for m in obj.modifiers):
            raise ValueError(f'{obj.name} の魚眼モディファイアを特定できません')
        if not all(find_modifier(obj, r) for r in t.modifiers):
            raise ValueError(f'{obj.name} の登録内容が変更されています。自動分離を中止しました')
    helper = s.helper_collection if inherited else None
    if helper and (not s.helper_collection_id or helper.get('gyogan_helpers_id') != s.helper_collection_id
                   or len(inherited) != len(s.targets) or helper.name not in root.children
                   or any(not o.get(OWNER) in conflicts for o in helper.all_objects)
                   or any(c.get(OWNER) not in conflicts for c in helper.children_recursive)):
        raise ValueError('補助コレクションに別の登録やユーザーデータがあるため分離しません')

    objects, collections, undo = {}, {}, []
    restore = _layer_state(scene) if shared else None
    def swap(links, old, new):
        links.link(new)
        undo.append(lambda: links.unlink(new))
        links.unlink(old)
        undo.append(lambda: links.link(old))
    try:
        for source in shared:
            local = objects[source] = source.copy()
            local[ALIAS] = source.get(ALIAS, source.name)
        for source, local in objects.items():
            if source.parent in objects:
                local.parent = objects[source.parent]
        for c in cloned:
            collections[c] = c.copy()
            collections[c][COLLECTION_ALIAS] = c.get(COLLECTION_ALIAS, c.name)
        for c in branches:
            dst = collections.get(c, c)
            for child in list(c.children):
                if child in collections:
                    swap(dst.children, child, collections[child])
            for source in list(c.objects):
                if source in objects:
                    swap(dst.objects, source, objects[source])
        if restore:
            restore(collections, objects)
    except Exception:
        for revert in reversed(undo):
            revert()
        if restore:
            restore({}, {})
        for c in collections.values():
            bpy.data.collections.remove(c)
        for obj in objects.values():
            bpy.data.objects.remove(obj, do_unlink=True)
        raise

    with presets._batch(scene):
        for t in rigs:
            for r in t.outputs:
                restore_visibility(r, scene)
        for source, record in cache.items():
            local = objects.get(source, source)
            for r in record.modifiers:
                mod = find_modifier(local, r)
                if mod:
                    local.modifiers.remove(mod)
            if source not in objects and record.token in conflicts:
                original = conflicts[record.token].source
                if original:
                    local[ALIAS] = original.get(ALIAS, original.name)
        for preset in s.presets:
            for item in preset.entries:
                if item.source in objects:
                    item.source = objects[item.source]
            if preset.center_object in objects:
                preset.center_object = objects[preset.center_object]
            if preset.target_collection in collections:
                preset.target_collection = collections[preset.target_collection]
        for item in s.manual_targets:
            if item.source in objects:
                item.source = objects[item.source]
        if s.center_object in objects:
            s.center_object = objects[s.center_object]
        if s.target_collection in collections:
            s.target_collection = collections[s.target_collection]
        # FULL_COPY already remaps RNA collection pointers. Old JSON stocks
        # still use the original name. Pair only corresponding preset slots.
        if owner_scenes:
            owner = next(iter(owner_scenes)).gyogan
            pairs = [(s.target_collection, owner.target_collection)]
            saved = {p.uuid: p for p in owner.presets}
            pairs.extend((p.target_collection, saved[p.uuid].target_collection)
                         for p in s.presets if p.uuid in saved)
            for local, original in pairs:
                if (local and original and local != original and local not in foreign
                        and local in tree and original in foreign and local.is_editable
                        and not local.get(COLLECTION_ALIAS)):
                    local[COLLECTION_ALIAS] = original.get(COLLECTION_ALIAS, original.name)
        for i in reversed(range(len(s.targets))):
            if s.targets[i].token in conflicts:
                s.targets.remove(i)
        if helper:
            s.helper_collection = None
            s.helper_collection_id = ''
            if helper in foreign:
                root.children.unlink(helper)
        for token in conflicts:
            cleanup_generated(scene, token)
        if inherited:
            s.cache_family = uuid.uuid4().hex
        if helper and helper not in foreign and not helper.children and not helper.objects:
            bpy.data.collections.remove(helper)
    targets.request(scene, retry=True)
    return objects
