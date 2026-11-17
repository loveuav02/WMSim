"""自动搭建 Cesium 北京卫星图关卡（v2：用 SubobjectDataSubsystem 加叠加层）。
日志: F:/sim_gen/output/build_cesium_log.txt
"""
import unreal
import io
import traceback

LOG = r"F:\sim_gen\output\build_cesium_log.txt"
lines = []


def w(s):
    lines.append(str(s))


MAP = "/Game/Maps/CesiumBeijing"
LAT, LON, H = 39.909, 116.397, 50.0
ESRI = ("https://server.arcgisonline.com/ArcGIS/rest/services/"
        "World_Imagery/MapServer/tile/{z}/{y}/{x}")


def add_component(actor, cls, name):
    """用 SubobjectDataSubsystem 给 actor 加组件，再从 actor 上按类型找回来。"""
    before = len(actor.get_components_by_class(cls))
    sds = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    root = sds.k2_gather_subobject_data_for_instance(actor)[0]
    params = unreal.AddNewSubobjectParams(parent_handle=root,
                                          new_class=cls,
                                          blueprint_context=None)
    handle, fail = sds.add_new_subobject(params)
    if str(fail):
        raise RuntimeError("add_new_subobject: %s" % fail)
    sds.rename_subobject(handle, name)
    comps = actor.get_components_by_class(cls)
    if len(comps) <= before:
        raise RuntimeError("组件添加后未在 actor 上找到")
    return comps[-1]


def get_or_add(actor, cls, name):
    comps = actor.get_components_by_class(cls)
    if comps:
        return comps[0], False
    return add_component(actor, cls, name), True


try:
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if les.load_level(MAP):
        w("[1] 加载已有地图 %s" % MAP)
    else:
        w("[1] new_level -> %s" % les.new_level(MAP))
    world = unreal.EditorLevelLibrary.get_editor_world()
    w("    world: %s" % world.get_name())

    actors = unreal.EditorLevelLibrary.get_all_level_actors()
    w("[1b] 关卡现有 actor 数: %d" % len(actors))

    # ---------- 2. 地理参考（已存在则复用） ----------
    geo = None
    for a in actors:
        if isinstance(a, unreal.CesiumGeoreference):
            geo = a
            break
    if geo is None:
        geo = unreal.EditorLevelLibrary.spawn_actor_from_class(
            unreal.CesiumGeoreference, unreal.Vector(0, 0, 0))
    geo.set_editor_property("origin_latitude", LAT)
    geo.set_editor_property("origin_longitude", LON)
    geo.set_editor_property("origin_height", H)
    geo.set_actor_label("CesiumGeoreference")
    w("[2] georeference: lat=%.4f lon=%.4f h=%.1f" % (LAT, LON, H))

    # ---------- 3. 地形 tileset ----------
    ts = None
    for a in actors:
        if isinstance(a, unreal.Cesium3DTileset):
            ts = a
            break
    if ts is None:
        ts = unreal.EditorLevelLibrary.spawn_actor_from_class(
            unreal.Cesium3DTileset, unreal.Vector(0, 0, 0))
    ts.set_actor_label("CesiumWorldTerrain")

    cur = ts.get_editor_property("tileset_source")
    w("[3] tileset_source 当前值 = %r" % (cur,))
    try:
        t = type(cur)
        ts.set_editor_property("tileset_source", t.FROM_ELLIPSOID)
        w("    设为 FROM_ELLIPSOID（椭球球面 + Esri 影像，免 ion 令牌）")
    except Exception as e:
        w("    设置 source 失败: %s" % e)

    ts.set_editor_property("ion_asset_id", 1)
    w("[3b] ion_asset_id = %d, 现在 source=%r" %
      (1, ts.get_editor_property("tileset_source")))

    # ---------- 4a. Esri 卫星影像 ----------
    try:
        ov, created = get_or_add(ts, unreal.CesiumUrlTemplateRasterOverlay, "EsriImagery")
        set_prop = None
        for prop in ("url", "template_url", "url_template", "tile_url"):
            try:
                ov.get_editor_property(prop)
                ov.set_editor_property(prop, ESRI)
                set_prop = prop
                break
            except Exception:
                continue
        w("[4a] Esri overlay (新建=%s) url 属性=%s" % (created, set_prop))
        try:
            ov.set_editor_property("projection",
                unreal.CesiumUrlTemplateRasterOverlayProjection.WEB_MERCATOR)
        except Exception:
            pass
        try:
            ov.set_editor_property("material_layer_key", "Esri")
        except Exception as e:
            w("    material_layer_key 失败: %s" % e)
        ov.set_editor_property("maximum_level", 19)
        ov.set_editor_property("maximum_screen_space_error", 4.0)
    except Exception:
        w("[4a] Esri overlay 失败:\n%s" % traceback.format_exc())

    # ---------- 4b. 移除 Bing（ion 令牌问题，暂不使用） ----------
    try:
        comps = ts.get_components_by_class(unreal.CesiumIonRasterOverlay)
        for c in comps:
            c.destroy_component(False)
        w("[4b] Bing overlay 移除 (%d 个)" % len(comps))
    except Exception:
        w("[4b] Bing overlay 处理失败:\n%s" % traceback.format_exc())

    # ---------- 5. 灯光 ----------
    suns = [a for a in actors if isinstance(a, unreal.DirectionalLight)]
    sun = suns[0] if suns else unreal.EditorLevelLibrary.spawn_actor_from_class(
        unreal.DirectionalLight, unreal.Vector(0, 0, 0))
    sun.set_actor_rotation(unreal.Rotator(pitch=-40.0, yaw=200.0, roll=0.0), False)
    sun.set_actor_label("Sun")
    w("[5] DirectionalLight ok")

    # ---------- 6. PlayerStart ----------
    pss = [a for a in actors if isinstance(a, unreal.PlayerStart)]
    if not pss:
        ps = unreal.EditorLevelLibrary.spawn_actor_from_class(
            unreal.PlayerStart, unreal.Vector(0, 0, 5000))
        ps.set_actor_label("AirSimOrigin")
        w("[6] PlayerStart @ (0,0,50m)")
    else:
        w("[6] PlayerStart 已存在")

    # ---------- 7. 保存 ----------
    w("[7] save -> %s" % les.save_current_level())
    w("actor 总数: %d" % len(unreal.EditorLevelLibrary.get_all_level_actors()))

except Exception:
    w("FATAL:\n%s" % traceback.format_exc())

io.open(LOG, "w", encoding="utf-8").write("\n".join(lines))
