# Installed on the 1505/1506 web candidate only. Keep the original file read-only.
_AIR56_PAIR = (2026121505, 2026121506)
_AIR56_ORIGIN = (2026092901, 2026100601)
_AIR56_CONTRACT = {"rpc_schema_version": 3, "mc_capabilities": 1, "mc_mcsdk_telemetry": 1}
_AIR56_REFERENCE_SHA = "a89603c26f3dfa6287c304134121028db6ebdb9adeda4b58d99040530ffeea17"


def _air56_bus_identity(pair):
    return dict(_AIR56_CONTRACT, fw_build=pair[0], mc_fw_build=pair[1])


def _air56_bus_peer(status):
    if not isinstance(status, dict):
        return False
    expected = _air56_bus_identity(_AIR56_PAIR)
    for key, value in expected.items():
        raw = status.get("bp_mcsdk_telemetry" if key == "mc_mcsdk_telemetry" else key)
        if type(raw) is not int or raw != value:
            return False
    return status.get("bp_fw_build", _AIR56_PAIR[1]) == _AIR56_PAIR[1]


class VbusCalibrationStore(_VbusPointStore):
    """Keep calibration provenance separate from the current HV permission."""
    def __init__(self, path=None):
        self._reference = _VbusPointStore(path)
        self._source_ok = False
        if self._reference.path and self._reference.is_valid():
            with open(self._reference.path, "rb") as stream:
                data = stream.read()
            self._source_ok = (
                hashlib.sha256(data).hexdigest() == _AIR56_REFERENCE_SHA
                and self._reference._record == json.loads(data)
                and self._reference._record["identity"] == _air56_bus_identity(_AIR56_ORIGIN))
        super().__init__(self._reference.path + ".1505-1506.json" if self._reference.path else None)

    def accepts_reference(self, status):
        return self._source_ok and _air56_bus_peer(status)

    def _evaluate_locked(self, status=None):
        if status is not None and not _air56_bus_peer(status):
            return False, "unexpected measurement firmware or telemetry"
        if not self._load_error and not self._record and self._source_ok:
            return False, "reference verified; operating voltage check pending"
        if self._record:
            if self._record.get("identity") != _air56_bus_identity(_AIR56_PAIR):
                return False, "unexpected calibration owner"
            if "reference_sha256" in self._record:
                if (not self._source_ok or not isinstance(self._record.get("points"), dict)
                        or self._record["reference_sha256"] != _AIR56_REFERENCE_SHA
                        or self._record.get("zero_identity") != _air56_bus_identity(_AIR56_ORIGIN)
                        or self._record.get("points", {}).get("zero") != self._reference._record["points"]["zero"]):
                    return False, "reference provenance mismatch"
        return super()._evaluate_locked(status)

    def snapshot(self, status=None):
        with self._lock:
            result = super().snapshot(status)
            result["reference_accepted"] = self.accepts_reference(status)
            if result["reference_accepted"]:
                ref = self._reference.snapshot()
                result["reference_high_meter_vdc"] = ref["high_meter_vdc"]
                result["reference_high_mc_vdc"] = ref["high_mc_vdc"]
            return result

    def record_capture(self, capture, status):
        with self._lock:
            if not _air56_bus_peer(status):
                return False, "unexpected measurement firmware or telemetry", self.snapshot(status)
            try:
                meter = float(capture["meter_vdc"])
                spread = float(capture["mc_vdc"]["std"])
            except (KeyError, TypeError, ValueError, OverflowError):
                return False, "calibration capture is incomplete", self.snapshot(status)
            safe, reason = vbus_capture_precheck(status, meter)
            if not safe:
                return False, reason, self.snapshot(status)
            if not math.isfinite(spread) or spread < 0:
                return False, "invalid voltage deviation", self.snapshot(status)
            if meter >= VBUS_CAL_HV_MIN_METER_V and self._load_error:
                return False, "stored calibration rejected: " + self._load_error, self.snapshot(status)
            # Validate in memory first. Never commit an invalid span or a failed gain check.
            trial = _VbusPointStore()
            trial._record = json.loads(json.dumps(self._record))
            if meter >= VBUS_CAL_HV_MIN_METER_V and not trial._record and self.accepts_reference(status):
                source = self._reference._record
                trial._record = dict(schema=self.SCHEMA, identity=_air56_bus_identity(_AIR56_PAIR),
                    zero_identity=source["identity"], reference_sha256=_AIR56_REFERENCE_SHA,
                    points={"zero": source["points"]["zero"]})
            ok, reason, _ = trial.record_capture(capture, status)
            if not ok:
                return False, reason, self.snapshot(status)
            previous = self._record, self._load_error
            self._record, self._load_error = trial._record, ""
            if meter >= VBUS_CAL_HV_MIN_METER_V and not self._evaluate_locked(status)[0]:
                self._record, self._load_error = previous
                return False, "working voltage verification failed", self.snapshot(status)
            try:
                self._save_locked()
            except OSError:
                self._record, self._load_error = previous
                raise
            return True, reason, self.snapshot(status)

