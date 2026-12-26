#!/usr/bin/env python3
import os
import sys
import time

from openpilot.cereal import messaging
from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE
from openpilot.common.time_helpers import refresh_local_timezone
from openpilot.common.realtime import Priority, config_realtime_process, drop_realtime, set_core_affinity
from openpilot.common.version import terms_version, training_version
from openpilot.selfdrive.ui.ui_state import device, live_params, ui_state
from openpilot.starpilot.ui.presentation import Profile
from openpilot.starpilot.ui.startup import select_ui
from openpilot.starpilot.ui.wheel_input import poll_screen_off_wheel

# Keep BIG_UI true without initializing gui_app window
BIG_UI = True


def update_frame(preview=None, controllers=None, star=None, game_mode=None, arabesque=None):
  ui_state.update()
  refresh_local_timezone()
  if arabesque is not None:
    arabesque()
  if star is not None:
    star._poll_projection_bookmark(time.monotonic_ns())
    star._poll_projection_slc(time.monotonic_ns())
    poll_screen_off_wheel(star, device.awake, time.monotonic_ns())
    star._poll_detector()
  if game_mode is not None:
    game_mode()
  if controllers is not None:
    controllers.poll()
  if preview is not None:
    preview.poll()


def main():
  device_type = HARDWARE.get_device_type() if COMMA_HARDWARE else ""
  camera_core_ui = device_type in ("mici", "tici", "tizi")
  background_ui = camera_core_ui
  cores = {0, 1, 2, 7} if background_ui else {5}
  display_nice = 5 if background_ui else 0
  if background_ui:
    drop_realtime()
    os.setpriority(os.PRIO_PROCESS, 0, display_nice)
    set_core_affinity(list(cores))
  else:
    config_realtime_process(0, Priority.UI)

  # Critical: manager.py checks these before starting onroad processes like plannerd
  params_writer = live_params(ui_state.params)
  params_writer.put("HasAcceptedTerms", terms_version, block=True)
  params_writer.put("CompletedTrainingVersion", training_version, block=True)

  selection = select_ui(Profile.LARGE if BIG_UI else Profile.COMPACT, os.environ)
  print(f"UI: {'StarPilot' if selection.custom else 'upstream'} headless selected ({selection.reason})", file=sys.stderr, flush=True)
  star_ui = selection.custom

  # Note: gui_app.init_window("UI") is intentionally skipped for headless operation
  if star_ui:
    from openpilot.starpilot.ui.runtime_app import StarMainLayout, StarMiciMainLayout
    from openpilot.starpilot.controllers.runtime import ControllerRuntime
    from openpilot.starpilot.galaxy.settings import LiveContextSource

    layout = StarMainLayout() if BIG_UI else StarMiciMainLayout()
    controller_authority = LiveContextSource(ui_state.params, messages=ui_state.sm,
                                             borrowed_messages=True, evidence_wait_ms=0)
    controllers = None if ui_state.replay_clock is not None else ControllerRuntime(
      ui_state.params,
      actions=layout.star._favorite_actions,
      favorites=layout.star.favorites_owner.snapshot,
      invoke_favorite=layout.star.favorites_owner.invoke,
      authority=controller_authority,
      input_capture=lambda: None,
      vehicle=lambda: ui_state.CP,
      messages=lambda: ui_state.sm,
      speed_actions=getattr(layout.star, '_comma_speed_actions', None),
      keyed_actions=getattr(layout.star, '_favorite_render_actions', None)
    )
    preview = None
  else:
    layout = None
    preview = None
    controllers = None

  pm = messaging.PubMaster(['uiDebug'])
  star = layout.star if star_ui else None
  close_layout = getattr(layout, "close", None)

  try:
    while True:
      t0 = time.monotonic()
      update_frame(preview, controllers, star, None, None)
      cpu_time = time.monotonic() - t0

      if COMMA_HARDWARE and os.sched_getaffinity(0) != cores:
        try:
          set_core_affinity(list(cores))
        except OSError:
          pass

      msg = messaging.new_message('uiDebug')
      msg.uiDebug.cpuTimeMillis = cpu_time * 1000
      msg.uiDebug.frameTimeMillis = 50.0
      pm.send('uiDebug', msg)

      # Run headless loop at ~20 Hz to save CPU while keeping states alive
      elapsed = time.monotonic() - t0
      if elapsed < 0.05:
        time.sleep(0.05 - elapsed)
  except KeyboardInterrupt:
    pass
  finally:
    if star_ui:
      try:
        if controllers is not None:
          controllers.close()
      finally:
        if close_layout is not None:
          close_layout()
    elif BIG_UI and close_layout is not None:
      close_layout()


if __name__ == "__main__":
  main()
