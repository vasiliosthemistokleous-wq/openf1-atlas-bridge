"""Minimal ATLAS Stream API writer (gRPC), adapted from the iRacing bridge's atlas_writer.py.

Packet order (must be exact):
  CreateSession -> NewSessionPacket (both streams) -> ConfigurationPacket (both, essential)
  -> GetParameterDataFormatId (one per parameter) -> PeriodicDataPacket / MarkerPacket
  -> EndOfSessionPacket (both) -> EndSession
"""
import logging
import os
import sys
import time
from dataclasses import dataclass

import grpc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_generated"))

from ma.streaming.api.v1 import api_pb2, api_pb2_grpc  # noqa: E402
from ma.streaming.key_generator.v1 import key_generator_pb2, key_generator_pb2_grpc  # noqa: E402
from ma.streaming.open_data.v1 import open_data_pb2  # noqa: E402

log = logging.getLogger(__name__)
MAIN_STREAM = ""


@dataclass
class Parameter:
    identifier: str      # e.g. "Speed_VER:OpenF1"
    name: str
    units: str
    description: str
    min_value: float
    max_value: float
    frequency: float
    format_string: str = "%6.1f"
    labels: dict | None = None  # enum: {value: text}, shown by ATLAS via a text conversion


def _conversion(conv_id: str, labels: dict):
    keys = sorted(labels)
    return open_data_pb2.TextConversionDefinition(
        conversion_identifier=conv_id, input_values=[float(k) for k in keys],
        string_values=[str(labels[k]) for k in keys], default="")


class AtlasWriter:
    def __init__(self, stream_api="localhost:13579", key_generator="localhost:15379",
                 data_source="Default", stream="Stream1", app_name="OpenF1"):
        self.data_source, self.stream, self.app_name = data_source, stream, app_name
        self._ch = grpc.insecure_channel(stream_api)
        self._kg_ch = grpc.insecure_channel(key_generator)
        self._session = api_pb2_grpc.SessionManagementServiceStub(self._ch)
        self._dfmt = api_pb2_grpc.DataFormatManagerServiceStub(self._ch)
        self._writer = api_pb2_grpc.PacketWriterServiceStub(self._ch)
        self._keygen = key_generator_pb2_grpc.UniqueKeyGeneratorServiceStub(self._kg_ch)
        self.session_key = None
        self.format_ids: dict[str, int] = {}
        self._pkt_id = 0

    # -- plumbing ----------------------------------------------------------
    def check_connection(self):
        self._session.GetCurrentSessions(api_pb2.GetCurrentSessionsRequest(data_source=self.data_source))

    def _write(self, pkt, stream, essential=False):
        ptype = type(pkt).__name__.removesuffix("Packet")
        msg = open_data_pb2.Packet(type=ptype, content=pkt.SerializeToString(),
                                   session_key=self.session_key, is_essential=essential, id=self._pkt_id)
        self._pkt_id += 1
        self._writer.WriteDataPacket(api_pb2.WriteDataPacketRequest(detail=api_pb2.DataPacketDetails(
            message=msg, data_source=self.data_source, stream=stream, session_key=self.session_key)))

    def _both(self, pkt, essential=False):
        self._write(pkt, MAIN_STREAM, essential)
        self._write(pkt, self.stream, essential)

    # -- lifecycle ---------------------------------------------------------
    def start_session(self, identifier: str, params: list[Parameter], details: dict | None = None):
        """details: ATLAS session detail fields, e.g. {"Driver": ..., "Circuit": ...}."""
        self.session_key = self._session.CreateSession(api_pb2.CreateSessionRequest(
            data_source=self.data_source, identifier=identifier, type="Session", version=1,
            details=details or {})).session_key
        log.info("Session created: %s (%s)", identifier, self.session_key)

        self._both(open_data_pb2.NewSessionPacket(data_source=self.data_source))
        time.sleep(1)  # let the Stream API register the session

        config_id = self._keygen.GenerateUniqueKey(key_generator_pb2.GenerateUniqueKeyRequest(
            type=key_generator_pb2.KEY_TYPE_STRING)).string_key
        config = open_data_pb2.ConfigurationPacket(
            config_id=config_id,
            parameter_definitions=[open_data_pb2.ParameterDefinition(
                identifier=p.identifier, name=p.name, application_name=self.app_name,
                description=p.description, units=p.units, data_type=open_data_pb2.DATA_TYPE_FLOAT64,
                # Enum params: no numeric format, so SQLRace stores no FormatOverride ('%1.0f'
                # made ATLAS print the raw number instead of the text conversion label)
                format_string="" if p.labels else p.format_string,
                min_value=p.min_value, max_value=p.max_value,
                warning_min_value=p.min_value, warning_max_value=p.max_value,
                frequencies=[p.frequency],
                conversion=_conversion(f"{p.name}_enum", p.labels) if p.labels else None)
                for p in params],
            # Exactly ONE group, otherwise ATLAS silently shows zero parameters
            group_definitions=[open_data_pb2.GroupDefinition(
                identifier=self.app_name, application_name=self.app_name,
                name=self.app_name, description="OpenF1 replay")],
        )
        self._both(config, essential=True)
        log.info("Configuration sent: %d parameters", len(params))

        # One data format per parameter (one parameter per PeriodicDataPacket)
        for p in params:
            self.format_ids[p.identifier] = self._dfmt.GetParameterDataFormatId(
                api_pb2.GetParameterDataFormatIdRequest(
                    data_source=self.data_source, parameters=[p.identifier])).data_format_identifier
        return self.session_key


    def send_periodic(self, identifier: str, values, start_ns: int, interval_ns: int):
        """values: sequence of floats; NaN is sent as a MISSING sample."""
        samples = [open_data_pb2.DoubleSample(value=0.0, status=open_data_pb2.DATA_STATUS_MISSING)
                   if v != v else
                   open_data_pb2.DoubleSample(value=float(v), status=open_data_pb2.DATA_STATUS_VALID)
                   for v in values]
        self._write(open_data_pb2.PeriodicDataPacket(
            data_format=open_data_pb2.SampleDataFormat(data_format_identifier=self.format_ids[identifier]),
            start_time=start_ns, interval=interval_ns,
            columns=[open_data_pb2.SampleColumn(double_samples=open_data_pb2.DoubleSampleList(samples=samples))],
        ), self.stream)

    def send_marker(self, ts_ns: int, label: str, marker_type: str, description: str = "", value: int = 0):
        self._both(open_data_pb2.MarkerPacket(timestamp=ts_ns, label=label, type=marker_type,
                                              description=description, source="0", value=value),
                   essential=True)

    def end_session(self):
        if not self.session_key:
            return
        self._both(open_data_pb2.EndOfSessionPacket(data_source=self.data_source))
        self._session.EndSession(api_pb2.EndSessionRequest(data_source=self.data_source,
                                                            session_key=self.session_key))
        log.info("Session ended: %s", self.session_key)
        self.session_key = None

    def close(self):
        self._ch.close()
        self._kg_ch.close()
