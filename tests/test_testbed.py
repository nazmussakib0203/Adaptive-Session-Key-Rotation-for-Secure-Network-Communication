# Covers the testbed: lab-only addresses, the real key exchange, and fidelity to the simulator.
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "testbed"))
if "LIBCRYPTO" not in os.environ and Path("/opt/openssl-3.5/lib64/libcrypto.so.3").exists():
    os.environ["LIBCRYPTO"] = "/opt/openssl-3.5/lib64/libcrypto.so.3"

import apply_measurements  # noqa: E402
import client_agent  # noqa: E402
import gateway_agent  # noqa: E402
import kem  # noqa: E402
import measure  # noqa: E402
import wire  # noqa: E402

from rotation.runner import Job  # noqa: E402

pytestmark = pytest.mark.phase11


@pytest.fixture(scope="module")
def port():
    server = gateway_agent.Gateway(("127.0.0.1", 0), gateway_agent.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("address", ["8.8.8.8", "192.168.57.1", "10.0.2.15", "0.0.0.0", "::"])
def test_addresses_outside_the_lab_are_refused(address):
    with pytest.raises(ValueError):
        wire.lab_address(address)


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.56.10"])
def test_lab_addresses_are_accepted(address):
    assert wire.lab_address(address) == address


@pytest.mark.parametrize("regime", ["classical", "hybrid"])
def test_both_sides_agree_and_share_sizes_match_the_standards(regime):
    exchange = kem.KeyExchange(regime)
    share = exchange.generate()
    reply, secret = exchange.respond(share.public)
    assert (len(share.public), len(reply)) == kem.SHARE_BYTES[regime]
    assert exchange.finish(share, reply) == secret and len(secret) >= 32
    assert exchange.respond(share.public)[1] != secret


def test_a_damaged_reply_does_not_give_the_same_secret():
    exchange = kem.KeyExchange("hybrid")
    share = exchange.generate()
    reply, secret = exchange.respond(share.public)
    assert exchange.finish(share, bytes([reply[0] ^ 1]) + reply[1:]) != secret


@pytest.mark.parametrize("policy", ["bbkr", "tre"])
def test_real_gateway_takes_the_simulators_decisions(port, policy):
    job = Job(policy, "hybrid", 0.5, 300.0, 2531595852, overrides={"simulation.horizon_s": 43200.0})
    result = client_agent.run_scenario("127.0.0.1", port, job)
    assert result["same_rotation_times"] and result["rotations_testbed"] >= 1


def test_gateway_rejects_a_wrong_proof_and_an_early_message(port):
    channel = client_agent.connect("127.0.0.1", port, Job("static", "classical", 0.0, 0.0, 1))
    with pytest.raises(RuntimeError, match="agree"):
        channel.ask({"op": "finish", "proof": "00"})
    import socket
    fresh = wire.Channel(socket.create_connection(("127.0.0.1", port)))
    with pytest.raises(RuntimeError, match="first message"):
        fresh.ask({"op": "observe"})


def test_measurements_have_both_regimes_and_feed_only_the_measured_section(port):
    samples = measure.measure("127.0.0.1", port, 20, 2)
    assert samples.groupby("regime").size().to_dict() == {"classical": 20, "hybrid": 20}
    assert (samples[["latency_s", "gateway_cpu_s", "client_cpu_s"]] > 0).all(axis=None)
    before = (ROOT / "configs" / "calibration.yaml").read_text()
    after = apply_measurements.updated(before, {"regimes": measure.summarise(samples)}, "test")
    changed = [a for a, b in zip(before.splitlines(), after.splitlines(), strict=True) if a != b]
    assert len(changed) == 4 and all("_cpu_s:" in line for line in changed)


def test_manual_covers_every_required_topic_and_marks_untested_steps():
    text = (ROOT / "docs" / "DEPLOY_VM.md").read_text()
    for topic in ("NAT", "netplan", "nmcli", "X25519MLKEM768", "netem.sh", "measure.py", "taskset",
                  "snapshot", "scp", "Safety", "UNTESTED", "nftables"):
        assert topic in text, topic


@pytest.mark.parametrize("script", ["build_openssl.sh", "netem.sh"])
def test_shell_scripts_have_valid_syntax(script):
    subprocess.run(["bash", "-n", str(ROOT / "testbed" / script)], check=True)


def test_scenario_output_is_plain_json(port):
    job = Job("static", "classical", 0.0, 0.0, 2531595852, overrides={"simulation.horizon_s": 3600.0})
    json.dumps(client_agent.run_scenario("127.0.0.1", port, job))


def test_stepping_the_clock_with_progress_changes_nothing(capsys):
    from rotation.runner import prepare

    job = Job("bbkr", "hybrid", 1.0, 300.0, 3, overrides={"simulation.horizon_s": 6 * 3600.0})
    plain, stepped = prepare(job), prepare(job)
    plain.env.run()
    client_agent.advance(stepped.env, 6 * 3600.0, "check")
    assert [(r.start, r.end, r.reason) for r in plain.keys.rotations] == \
        [(r.start, r.end, r.reason) for r in stepped.keys.rotations]
    assert [e.duration for e in plain.exposures] == [e.duration for e in stepped.exposures]
    assert plain.env.now == stepped.env.now
    assert "[check] 6/6 sim hours (100%)" in capsys.readouterr().err
