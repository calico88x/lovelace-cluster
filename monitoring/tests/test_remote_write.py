"""Regression tests for Lovelace selective remote-write policy."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]

RELEASE = (
    ROOT
    / "monitoring"
    / "controllers"
    / "base"
    / "kube-prometheus-stack"
    / "release.yaml"
)

HEARTBEAT = "novalabs:cluster_heartbeat:timestamp_seconds"


class RemoteWritePolicyTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        content = RELEASE.read_text(encoding="utf-8")

        patterns = re.findall(
            r"(?m)^\s+regex:\s*'([^']+)'\s*$",
            content,
        )

        if len(patterns) != 1:
            raise AssertionError(
                "Expected exactly one remote-write regex"
            )

        cls.pattern = re.compile(patterns[0])

    def allowed(
        self,
        namespace="",
        job="",
        metric="",
        cluster="",
    ):
        labels = ";".join(
            (namespace, job, metric, cluster)
        )

        return self.pattern.fullmatch(labels) is not None

    def test_existing_icecast_metrics_preserved(self):
        self.assertTrue(
            self.allowed("radio", "icecast", "up")
        )
        self.assertTrue(
            self.allowed(
                "radio", "icecast", "icecast_listeners"
            )
        )

    def test_existing_liquidsoap_metrics_preserved(self):
        self.assertTrue(
            self.allowed(
                "radio", "liquidsoap-metrics", "up"
            )
        )

    def test_radio_metrics_with_cluster_label_preserved(self):
        self.assertTrue(
            self.allowed(
                "radio", "icecast", "up", "lovelace"
            )
        )

    def test_lovelace_heartbeat_allowed(self):
        self.assertTrue(
            self.allowed(
                metric=HEARTBEAT,
                cluster="lovelace",
            )
        )

    def test_unexpected_cluster_rejected(self):
        self.assertFalse(
            self.allowed(
                metric=HEARTBEAT,
                cluster="ops-lab",
            )
        )

    def test_unidentified_heartbeat_rejected(self):
        self.assertFalse(
            self.allowed(metric=HEARTBEAT)
        )

    def test_unrelated_recording_rule_rejected(self):
        self.assertFalse(
            self.allowed(
                metric="count:up1",
                cluster="lovelace",
            )
        )

    def test_unrelated_radio_job_rejected(self):
        self.assertFalse(
            self.allowed("radio", "other-exporter", "up")
        )

    def test_unrelated_namespace_rejected(self):
        self.assertFalse(
            self.allowed("default", "icecast", "up")
        )

    def test_kubernetes_metrics_rejected(self):
        self.assertFalse(
            self.allowed(
                "monitoring",
                "kube-state-metrics",
                "kube_node_status_condition",
            )
        )

    def test_source_prometheus_metrics_rejected(self):
        self.assertFalse(
            self.allowed(
                "monitoring",
                "kube-prometheus-stack-prometheus",
                "prometheus_build_info",
            )
        )

    def test_empty_identity_rejected(self):
        self.assertFalse(self.allowed())


if __name__ == "__main__":
    unittest.main(verbosity=2)
