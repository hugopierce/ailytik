import uuid
from types import SimpleNamespace

import docker.errors
import pytest

from ailytik_deployer.containers import Containers, DeployFailed, Refused

TENANT, APP = uuid.uuid4(), uuid.uuid4()


class FakeContainer:
    def __init__(self, labels, health="healthy"):
        self.labels, self.status, self.removed = labels, "running", False
        self.attrs = {"State": {"Health": {"Status": health}}}

    def reload(self): ...
    def logs(self, tail): return b"boom"
    def remove(self, force): self.removed = True


class FakeDocker:
    def __init__(self, existing=None, health="healthy"):
        self.existing, self.health, self.started = existing, health, []
        self.containers = SimpleNamespace(get=self._get, run=self._run)
        self.images = SimpleNamespace(get=lambda name: None)

    def _get(self, name):
        if not self.existing:
            raise docker.errors.NotFound("none")
        return self.existing

    def _run(self, image, command, **options):
        self.started.append((image, options))
        self.last = FakeContainer(options["labels"], self.health)
        return self.last


def mine():
    return FakeContainer({"ailytik.app": str(APP), "ailytik.tenant": str(TENANT)})


def test_sample_is_locked_down():
    fake = FakeDocker()
    Containers(fake, "apps").run("deploy", TENANT, APP, "sample")
    [(_, o)] = fake.started
    assert o["network"] == "apps" and o["read_only"] and o["cap_drop"] == ["ALL"] and o["user"] == "65534:65534"
    assert o["security_opt"] == ["no-new-privileges"] and o["mem_limit"] and o["pids_limit"] and o["nano_cpus"]
    assert not {"volumes", "mounts", "privileged", "ports", "environment", "devices", "cap_add"} & o.keys()


@pytest.mark.parametrize("action,revision", [
    ("exec", "sample"), ("", "sample"), ("deploy", "alpine:latest"), ("deploy", ""), ("DEPLOY", "sample"),
])
def test_refuses_anything_undefined(action, revision):
    fake = FakeDocker()
    with pytest.raises(Refused):
        Containers(fake, "apps").run(action, TENANT, APP, revision)
    assert not fake.started


@pytest.mark.parametrize("labels", [{}, {"ailytik.app": str(APP), "ailytik.tenant": str(uuid.uuid4())}])
@pytest.mark.parametrize("action", ["deploy", "stop"])
def test_never_touches_containers_it_does_not_own(labels, action):
    other = FakeContainer(labels)
    with pytest.raises(Refused):
        Containers(FakeDocker(other), "apps").run(action, TENANT, APP, "sample")
    assert not other.removed


def test_replaces_and_stops_its_own():
    for action in ("deploy", "stop"):
        old = mine()
        Containers(FakeDocker(old), "apps").run(action, TENANT, APP, "sample")
        assert old.removed


def test_unhealthy_container_is_removed_with_its_log():
    fake = FakeDocker(health="unhealthy")
    with pytest.raises(DeployFailed, match="boom"):
        Containers(fake, "apps").run("deploy", TENANT, APP, "sample")
    assert fake.last.removed
