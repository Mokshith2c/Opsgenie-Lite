"""Pydantic schemas: validated API inputs/outputs. Every metric and machine
carries an explicit data_source so REAL and SIMULATED data are never mixed."""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

DataSource = Literal["REAL", "SIMULATED"]


class MetricThresholdConfig(BaseModel):
    """Per-metric alert thresholds with hysteresis clear threshold (clear < warn < crit)."""

    warn: float = Field(gt=0)
    crit: float = Field(gt=0)
    clear: Optional[float] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_order(self) -> "MetricThresholdConfig":
        if self.crit <= self.warn:
            raise ValueError("crit must be strictly greater than warn")
        if self.clear is not None and self.clear >= self.warn:
            raise ValueError("clear must be strictly less than warn")
        return self


class MachineThresholdsConfig(BaseModel):
    """Optional per-machine threshold overrides."""

    cpu_percent: Optional[MetricThresholdConfig] = None
    ram_percent: Optional[MetricThresholdConfig] = None
    disk_percent: Optional[MetricThresholdConfig] = None
    temperature_c: Optional[MetricThresholdConfig] = None
    disk_io_errors: Optional[MetricThresholdConfig] = None
    network_spike_ratio: Optional[float] = Field(default=None, gt=1.0)
    network_crit_ratio: Optional[float] = Field(default=None, gt=1.0)
    network_clear_ratio: Optional[float] = Field(default=None, gt=0.0)

    @model_validator(mode="after")
    def _validate_network_order(self) -> "MachineThresholdsConfig":
        spike = self.network_spike_ratio if self.network_spike_ratio is not None else 3.0
        crit = self.network_crit_ratio if self.network_crit_ratio is not None else 6.0
        clear = self.network_clear_ratio if self.network_clear_ratio is not None else 2.2
        if crit <= spike:
            raise ValueError("network_crit_ratio must be strictly greater than network_spike_ratio")
        if clear >= spike:
            raise ValueError("network_clear_ratio must be strictly less than network_spike_ratio")
        return self


class MachineRegister(BaseModel):
    hostname: str = Field(min_length=1, max_length=128)
    os_name: str = Field(min_length=1, max_length=128)
    platform: Literal["windows", "linux", "simulated"]
    data_source: DataSource = "REAL"
    # A VirtualBox guest shares the host's physical hardware. Set this to the
    # host's machine_id so the two are never counted as independent servers.
    host_machine_id: Optional[str] = None
    # Physical rack (cooling / power domain) and upstream service dependencies
    rack: Optional[str] = Field(default=None, max_length=64)
    depends_on: list[str] = Field(default_factory=list, max_length=20)
    thresholds: Optional[MachineThresholdsConfig] = None
    # Previously issued machine_id; lets a re-registering agent keep its identity and history.
    machine_id: Optional[str] = Field(default=None, pattern=r"^m-[0-9a-f]{6,32}$")


class MachineRegistered(BaseModel):
    machine_id: str
    agent_token: str  # shown ONCE; only its SHA-256 hash is stored
    note: str = "Store this token securely. It cannot be retrieved again."


class ProcessInfo(BaseModel):
    name: str = Field(max_length=128)
    pid: int
    cpu_percent: float = Field(ge=0)
    memory_percent: float = Field(ge=0)


class MetricSample(BaseModel):
    timestamp: Optional[datetime] = None  # server time is used if omitted
    cpu_percent: float = Field(ge=0, le=100)
    ram_percent: float = Field(ge=0, le=100)
    disk_percent: float = Field(ge=0, le=100)
    net_bytes_sent: int = Field(ge=0)
    net_bytes_recv: int = Field(ge=0)
    net_sent_per_sec: Optional[float] = Field(default=None, ge=0)
    net_recv_per_sec: Optional[float] = Field(default=None, ge=0)
    uptime_seconds: Optional[int] = Field(default=None, ge=0)
    load_avg_1m: Optional[float] = Field(default=None, ge=0)
    # None means "Sensor unavailable". Never fabricate a temperature.
    temperature_c: Optional[float] = None
    # Optional hardware telemetry (None = sensor unavailable)
    fan_rpm: Optional[float] = Field(default=None, ge=0)
    disk_io_errors: Optional[int] = Field(default=None, ge=0)
    top_cpu_processes: list[ProcessInfo] = Field(default_factory=list, max_length=10)
    top_mem_processes: list[ProcessInfo] = Field(default_factory=list, max_length=10)


class HealthReport(BaseModel):
    machine_id: str
    hostname: str
    platform: str
    data_source: DataSource
    status: Literal["HEALTHY", "WARNING", "CRITICAL", "OFFLINE", "NO_DATA"]
    score: Optional[int]
    reasons: list[str]
    last_seen: Optional[datetime]
    latest: Optional[dict]
    temperature: str
    shares_resources_with: Optional[str] = None
    # Effective warn/crit levels for this machine, so the UI never duplicates threshold values
    thresholds: dict[str, dict[str, float]] = Field(default_factory=dict)


class IncidentAnalyzeRequest(BaseModel):
    machine_id: str = Field(min_length=1, max_length=64)
    alert_id: Optional[str] = None


class RemediationApproveRequest(BaseModel):
    action_id: Optional[str] = None
    approved_by: str = Field(default="operator", min_length=1, max_length=64)
    approved: bool = True
    execution_target: Literal["simulated", "real"] = "simulated"


class SimulatorStepRequest(BaseModel):
    steps: int = Field(default=1, ge=1, le=100)


class SimulatorStartRequest(BaseModel):
    interval_seconds: float = Field(default=3.0, ge=1.0, le=60.0)


class FaultInjectRequest(BaseModel):
    machine_id: str = Field(min_length=1, max_length=64)
    fault_type: str = Field(min_length=1, max_length=64)
    intensity: float = Field(default=1.0, ge=0.3, le=2.0)


class SimulatorRemediateRequest(BaseModel):
    machine_id: str = Field(min_length=1, max_length=64)
    action_id: str = Field(min_length=1, max_length=64)
    human_approved: bool = False
    incident_id: Optional[str] = None
    execution_target: Literal["simulated", "real"] = "simulated"


class OperatingModeRequest(BaseModel):
    mode: Literal["observe", "simulate"]
