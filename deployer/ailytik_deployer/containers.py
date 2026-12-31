"""The only code that talks to Docker.

A job names an application and a revision. Everything else about the container
(image, mounts, network, limits, privileges) is decided here.
"""

import time
import uuid

import docker
import docker.errors
from docker.types import Healthcheck

LABEL = "ailytik.app"
SAMPLE_IMAGE = "python:3.12-slim"
SAMPLE_PAGE = "import http.server as h\nh.HTTPServer(('', 8080), h.SimpleHTTPRequestHandler).serve_forever()"
SAMPLE_CHECK = "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/', timeout=2)"
READY_TIMEOUT_SECONDS = 60


class Refused(Exception):
    """The job is not something the deployer does."""


class DeployFailed(Exception):
    pass


class Containers:
    def __init__(self, client: docker.DockerClient, network: str):
        self.client, self.network = client, network

    def run(self, action: str, tenant_id: uuid.UUID, app_id: uuid.UUID, revision: str) -> str:
        if action == "deploy":
            if revision != "sample":
                raise Refused(f"unknown revision {revision!r}")
            return self._deploy_sample(tenant_id, app_id)
        if action == "stop":
            return self._stop(tenant_id, app_id)
        raise Refused(f"unknown action {action!r}")

    @staticmethod
    def name(app_id: uuid.UUID) -> str:
        return f"ailytik-app-{uuid.UUID(str(app_id))}"

    def _find(self, tenant_id, app_id):
        try:
            container = self.client.containers.get(self.name(app_id))
        except docker.errors.NotFound:
            return None
        # Never touch a container this service did not create for this tenant.
        if container.labels.get(LABEL) != str(app_id) or container.labels.get("ailytik.tenant") != str(tenant_id):
            raise Refused("a container with this name belongs to something else")
        return container

    def _stop(self, tenant_id, app_id) -> str:
        container = self._find(tenant_id, app_id)
        if not container:
            return "Nothing was running."
        container.remove(force=True)
        return "Stopped."

    def _deploy_sample(self, tenant_id, app_id) -> str:
        self._stop(tenant_id, app_id)
        try:
            self.client.images.get(SAMPLE_IMAGE)
        except docker.errors.ImageNotFound:
            self.client.images.pull(SAMPLE_IMAGE)
        container = self.client.containers.run(
            SAMPLE_IMAGE,
            ["python", "-c", SAMPLE_PAGE],
            name=self.name(app_id),
            detach=True,
            network=self.network,
            labels={LABEL: str(app_id), "ailytik.tenant": str(tenant_id)},
            working_dir="/tmp",
            user="65534:65534",
            read_only=True,
            tmpfs={"/tmp": "size=16m"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            mem_limit="256m",
            nano_cpus=500_000_000,
            pids_limit=64,
            restart_policy={"Name": "unless-stopped"},
            healthcheck=Healthcheck(test=["CMD", "python", "-c", SAMPLE_CHECK], interval=2_000_000_000, retries=10),
        )
        self._wait_until_healthy(container)
        return "The sample container is running and healthy."

    @staticmethod
    def _wait_until_healthy(container) -> None:
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            container.reload()
            health = container.attrs["State"].get("Health", {}).get("Status")
            if health == "healthy":
                return
            if health == "unhealthy" or container.status == "exited":
                break
            time.sleep(1)
        logs = container.logs(tail=20).decode(errors="replace")
        container.remove(force=True)
        raise DeployFailed(f"The container did not become healthy.\n{logs}")
