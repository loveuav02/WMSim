"""在地图里加一个观景相机，方便用 Pilot 模式从 2km 高空俯瞰北京。
日志: F:/sim_gen/output/viewpoint_log.txt
"""
import unreal
import io
import traceback

LOG = r"F:\sim_gen\output\viewpoint_log.txt"
MAP = "/Game/Maps/CesiumBeijing"
lines = []

try:
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    les.load_level(MAP)
    exists = [a for a in unreal.EditorLevelLibrary.get_all_level_actors()
              if isinstance(a, unreal.CameraActor)
              and a.get_actor_label() == "Viewpoint_Beijing"]
    if exists:
        cam = exists[0]
        lines.append("观景相机已存在")
    else:
        cam = unreal.EditorLevelLibrary.spawn_actor_from_class(
            unreal.CameraActor, unreal.Vector(0, 0, 200000))
        cam.set_actor_label("Viewpoint_Beijing")
        lines.append("观景相机已创建 @ 2000m 高空")
    cam.set_actor_rotation(unreal.Rotator(pitch=-40.0, yaw=0.0, roll=0.0), False)

    world = unreal.EditorLevelLibrary.get_editor_world()
    lines.append("save: %s / %s" % (
        les.save_current_level(),
        unreal.EditorLoadingAndSavingUtils.save_map(world, MAP)))
except Exception:
    lines.append("FATAL:\n%s" % traceback.format_exc())

io.open(LOG, "w", encoding="utf-8").write("\n".join(lines))
