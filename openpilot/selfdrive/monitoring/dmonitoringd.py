#!/usr/bin/env python3
from openpilot.cereal import log
import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper, config_realtime_process

AlertLevel = log.DriverMonitoringState.AlertLevel
MonitoringPolicy = log.DriverMonitoringState.MonitoringPolicy


def dmonitoringd_thread():
  config_realtime_process([0, 1, 2, 3], 5)

  params = Params()
  pm = messaging.PubMaster(['driverMonitoringState'])

  # Subscribe to the same core topics so valid=sm.all_checks(...) matches upstream timing
  required = ['driverStateV2', 'extrinsicsCalibration', 'carState', 'selfdriveState', 'modelV2']
  sm = messaging.SubMaster(required)

  rk = Ratekeeper(20, print_delay_threshold=None)
  is_rhd = params.get_bool("IsRhdDetected")
  step = 0

  while True:
    sm.update(0)
    valid = sm.all_checks(required)

    dat = messaging.new_message('driverMonitoringState', valid=valid)
    dm = dat.driverMonitoringState

    dm.alertLevel = AlertLevel.none
    dm.activePolicy = MonitoringPolicy.vision
    dm.isRHD = is_rhd
    dm.lockout = False
    dm.alwaysOnLockout = False
    dm.noResponseForceDecel = False
    dm.step = step

    # Populate full visionPolicyState fields expected downstream
    dm.visionPolicyState.awarenessPercent = 100
    dm.visionPolicyState.isDistracted = False
    dm.visionPolicyState.faceDetected = True
    dm.visionPolicyState.pose.calibrated = True

    # Populate full wheeltouchPolicyState fields expected downstream
    dm.wheeltouchPolicyState.awarenessPercent = 100

    pm.send('driverMonitoringState', dat)
    step += 1
    rk.keep_time()


def main():
  dmonitoringd_thread()


if __name__ == '__main__':
  main()
