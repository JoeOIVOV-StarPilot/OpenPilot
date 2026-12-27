#!/usr/bin/env python3
import os
import sys
import time

from openpilot.cereal import messaging
from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE
from openpilot.common.time_helpers import refresh_local_timezone
from openpilot.common.realtime import Priority, Ratekeeper, config_realtime_process, drop_realtime, set_core_affinity
from openpilot.common.version import terms_version, training_version
from openpilot.selfdrive.ui.ui_state import live_params, ui_state
from openpilot.starpilot.ui.startup import slc_action_transport_enabled

DETECTOR_CHECK_S = 5.0


def setup_projection_receivers():
  """Optional StarPort / Android Auto background receivers without any GUI."""
  bookmarks = None
  slc = None
  if getattr(ui_state, "replay_clock", None) is None:
    try:
      from openpilot.starpilot.system.starport.projection_bookmark import BookmarkReceiver
      bookmarks = BookmarkReceiver()
    except Exception:
      pass
    try:
      if slc_action_transport_enabled(os.environ, ui_state.params):
        from openpilot.starpilot.system.starport.projection_slc_action import SlcActionReceiver
        from openpilot.starpilot.ui.slc_action_dispatch import SlcActionDispatcher
        from openpilot.starpilot.ui.runtime_snapshot import current_message, display_message

        slc_pub = messaging.PubMaster(["slcAction"])

        def live_slc_msg(now_ns: int):
          if not ui_state.started:
            return None
          after = ui_state.started_frame
          if (display_message(ui_state.sm, "carState", now_ns, after_frame=after) is None or
              display_message(ui_state.sm, "controlsState", now_ns, after_frame=after) is None or
              ui_state.CP is None):
            return None
          return current_message(ui_state.sm, "slcState", now_ns, after_frame=after)

        dispatcher = SlcActionDispatcher(slc_pub, live_slc_msg)
        slc = (SlcActionReceiver(), dispatcher)
    except Exception:
      pass
  return bookmarks, slc


def setup_detector_feed():
  """Initialize StarPilot's Uniden radar detector feed without UI widgets."""
  try:
    from openpilot.starpilot.uniden.feed import DetectorFeed
    return DetectorFeed()
  except Exception:
    return None


def main():
  device_type = HARDWARE.get_device_type() if COMMA_HARDWARE else ""
  camera_core_ui = device_type in ("mici", "tici", "tizi")
  cores = {0, 1, 2, 7} if camera_core_ui else {5}
  display_nice = 5 if camera_core_ui else 0

  if camera_core_ui:
    drop_realtime()
    os.setpriority(os.PRIO_PROCESS, 0, display_nice)
    set_core_affinity(list(cores))
  else:
    config_realtime_process(0, Priority.UI)

  # Critical: unblocks manager.py onroad checks so plannerd starts
  params_writer = live_params(ui_state.params)
  params_writer.put("HasAcceptedTerms", terms_version, block=True)
  params_writer.put("CompletedTrainingVersion", training_version, block=True)

  bookmarks, slc = setup_projection_receivers()
  detector_feed = setup_detector_feed()
  detector_checked_at = -DETECTOR_CHECK_S
  detector_configured = False

  pm = messaging.PubMaster(["uiDebug"])
  rk = Ratekeeper(20, print_delay_threshold=None)

  print("UI: Headless StarPilot backend started (Uniden + plannerd unblocked, no raylib)", file=sys.stderr, flush=True)

  try:
    while True:
      t0 = time.monotonic()
      ui_state.update()
      refresh_local_timezone()

      now_ns = time.monotonic_ns()
      if bookmarks is not None and ui_state.started:
        stamp = int(ui_state.sm.logMonoTime["carState"])
        bookmarks.drain(now_ns, stamp, authorized=True)

      if slc is not None:
        receiver, dispatcher = slc
        for req in receiver.drain(now_ns):
          if ui_state.started:
            dispatcher.dispatch(req)

      # Keep Uniden DetectorFeed watchdog satisfied (>1 Hz) and stream GPS/speed context while onroad
      if detector_feed is not None:
        if t0 - detector_checked_at >= DETECTOR_CHECK_S:
          detector_checked_at = t0
          try:
            config = ui_state.params.get("UnidenConfig")
          except (TypeError, ValueError):
            config = None
          detector_configured = (
            isinstance(config, dict)
            and config.get("enabled") is True
            and bool(config.get("address"))
          )
        detector_feed.set_enabled(
          detector_configured
          and bool(ui_state.started)
          and getattr(ui_state, "replay_clock", None) is None
        )

      cpu_time = time.monotonic() - t0

      if COMMA_HARDWARE and os.sched_getaffinity(0) != cores:
        try:
          set_core_affinity(list(cores))
        except OSError:
          pass

      msg = messaging.new_message("uiDebug")
      msg.uiDebug.cpuTimeMillis = cpu_time * 1000
      msg.uiDebug.frameTimeMillis = 50.0
      pm.send("uiDebug", msg)

      rk.keep_time()
  except KeyboardInterrupt:
    pass
  finally:
    if detector_feed is not None:
      detector_feed.close()
    if bookmarks is not None:
      bookmarks.close()
    if slc is not None:
      slc[0].close()


if __name__ == "__main__":
  main()
