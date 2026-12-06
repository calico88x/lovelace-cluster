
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

KSM_JOB = "kube-state-metrics"
KSM_SERVICE = "kube-prometheus-stack-kube-state-metrics"
KSM_ENDPOINT = "http"

KSM_METRICS = (
    "up",
    "kube_node_status_condition",
    "kube_deployment_spec_replicas",
    "kube_deployment_status_replicas_available",
    "kube_statefulset_replicas",
    "kube_statefulset_status_replicas_ready",
    "kube_daemonset_status_desired_number_scheduled",
    "kube_daemonset_status_number_ready",
    "kube_pod_container_status_waiting_reason",
    "kube_pod_init_container_status_waiting_reason",
    "kube_pod_status_unschedulable",
    "kube_pod_status_phase",
    "kube_pod_deletion_timestamp",
    "kube_pod_info",
    "kube_persistentvolumeclaim_status_phase",
    "kube_persistentvolumeclaim_info",
    "kube_pod_spec_volumes_persistentvolumeclaims_info",
)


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

        source_labels = re.search(
            r"(?m)^\s+- sourceLabels:\s*\n"
            r"((?:[ \t]+- [^\r\n]+\r?\n)+)",
            content,
        )

        if source_labels is None:
            raise AssertionError(
                "Remote-write source labels not found"
            )

        cls.source_labels = tuple(
            line.strip()[2:]
            for line in source_labels.group(1).splitlines()
        )

    def allowed(
        self,
        namespace="",
        job="",
        metric="",
        cluster="",
        service="",
        endpoint="",
    ):
        labels = ";".join(
            (
                namespace,
                job,
                metric,
                cluster,
                service,
                endpoint,
            )
        )

        return self.pattern.fullmatch(labels) is not None

    def ksm_allowed(self, metric, **overrides):
        labels = {
            "namespace": "monitoring",
            "job": KSM_JOB,
            "metric": metric,
            "service": KSM_SERVICE,
            "endpoint": KSM_ENDPOINT,
        }

        labels.update(overrides)

        return self.allowed(**labels)

    def test_source_label_order(self):
        self.assertEqual(
            self.source_labels,
            (
                "namespace",
                "job",
                "__name__",
                "cluster",
                "service",
                "endpoint",
            ),
        )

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

    def test_radio_metrics_with_target_labels_preserved(self):
        self.assertTrue(
            self.allowed(
                "radio",
                "icecast",
                "up",
                "lovelace",
                "icecast",
                "metrics",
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

    def test_selected_ksm_metrics_allowed(self):
        for metric in KSM_METRICS:
            with self.subTest(metric=metric):
                self.assertTrue(
                    self.ksm_allowed(metric)
                )

    def test_application_namespaces_preserved(self):
        for namespace in (
            "radio",
            "minecraft",
            "minecraft-create",
            "linkding",
            "flux-system",
            "cert-manager",
            "kube-system",
            "future-application",
        ):
            with self.subTest(namespace=namespace):
                self.assertTrue(
                    self.ksm_allowed(
                        "kube_deployment_spec_replicas",
                        namespace=namespace,
                    )
                )

    def test_empty_object_namespace_allowed(self):
        self.assertTrue(
            self.ksm_allowed(
                "kube_node_status_condition",
                namespace="",
            )
        )

    def test_unselected_ksm_metrics_rejected(self):
        for metric in (
            "kube_secret_info",
            "kube_configmap_info",
            "kube_pod_labels",
            "kube_pod_annotations",
            "kube_deployment_created",
            "kube_state_metrics_build_info",
        ):
            with self.subTest(metric=metric):
                self.assertFalse(
                    self.ksm_allowed(metric)
                )

    def test_selected_metric_wrong_job_rejected(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition",
                job="unrelated-exporter",
            )
        )

    def test_selected_metric_wrong_service_rejected(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition",
                service="unrelated-service",
            )
        )

    def test_selected_metric_missing_service_rejected(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition",
                service="",
            )
        )

    def test_selected_metric_wrong_endpoint_rejected(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition",
                endpoint="metrics",
            )
        )

    def test_selected_metric_missing_endpoint_rejected(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition",
                endpoint="",
            )
        )

    def test_metric_name_prefix_not_sufficient(self):
        self.assertFalse(
            self.ksm_allowed(
                "kube_node_status_condition_unexpected"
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
