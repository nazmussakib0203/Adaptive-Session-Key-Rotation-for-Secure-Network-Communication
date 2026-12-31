# Deploying the testbed on two virtual machines

Two VMs check the simulator against reality: **gw** (Ubuntu: gateway, policy code, console) and **attacker**
(Kali: client and adversary). They measure real CPU time, bytes and latency per rotation for X25519 and
X25519MLKEM768, and replay whole sessions. VM results are for calibration and fidelity only; they are never reported
as research results.

**Safety.** Use only your own two VMs on the isolated lab network. The agents refuse every address outside
`192.168.56.0/24` and loopback. Never point them, or any other Kali tool, at another machine.

**What was tested.** The build environment was one Linux container, not two VMs. Steps marked **UNTESTED** were
written from the documentation listed in section 11 and have not been run. The agents, the measurement script,
the OpenSSL library and the firewall rule file were run in that container on loopback; see section 10.

## 1. Requirements

| | gw (Ubuntu 26.04 LTS Server) | attacker (Kali 2026.3) |
|---|---|---|
| vCPU | 2 | 2 |
| Memory | 4 GB | 4 GB |
| Disk | 25 GB | 30 GB |
| Lab address | 192.168.56.10 | 192.168.56.20 |

These sizes are a suggestion with headroom, not a measured minimum. The host needs hardware virtualisation, about 12 GB
of memory and 60 GB of free disk. Commands below use VirtualBox. VMware, Hyper-V and KVM work with the same design: one
NAT adapter and one host-only adapter (on Hyper-V an *internal* switch).

## 2. Network design

| Adapter | Mode | Purpose | When it is on |
|---|---|---|---|
| 1 | NAT | Package installs and updates | Setup only |
| 2 | Host-only, `192.168.56.0/24` | All lab traffic, console tunnel, file copies | Always |

- **NAT** lets a VM reach the internet through the host. Nothing outside can start a connection to it, and two VMs on
  plain NAT cannot see each other. (A *NAT Network* would let them, but the lab network already does that.)
- **Host-only** connects the VMs and the host, and has no route to the internet. Adversary traffic belongs here.

**UNTESTED**, on the host. On Linux and Windows:

```
VBoxManage hostonlyif create
VBoxManage hostonlyif ipconfig vboxnet0 --ip=192.168.56.1 --netmask=255.255.255.0
VBoxManage modifyvm gw --nic1=nat --nic2=hostonly --host-only-adapter2=vboxnet0
VBoxManage modifyvm attacker --nic1=nat --nic2=hostonly --host-only-adapter2=vboxnet0
```

On Windows the interface has a longer name; `VBoxManage list hostonlyifs` shows it. On macOS use a host-only *network*:

```
VBoxManage hostonlynet add --name=lab --netmask=255.255.255.0 --lower-ip=192.168.56.100 --upper-ip=192.168.56.200 --enable
VBoxManage modifyvm gw --nic1=nat --nic2=hostonlynet --host-only-net2=lab
VBoxManage modifyvm attacker --nic1=nat --nic2=hostonlynet --host-only-net2=lab
```

No port forwarding is needed, because the host reaches both VMs on the host-only network.

## 3. Addresses inside the VMs

Find the interface names with `ip -br link`. The first is usually NAT, the second the lab. Replace `enp0s8` and `eth1` below.

**gw, UNTESTED.** Create `/etc/netplan/60-lab.yaml`, then run `sudo chmod 600 /etc/netplan/60-lab.yaml` and `sudo netplan try`:

```yaml
network:
  version: 2
  renderer: networkd
  ethernets:
    enp0s8:
      addresses:
        - 192.168.56.10/24
```

**attacker, UNTESTED** (Kali uses NetworkManager):

```
sudo nmcli connection add type ethernet ifname eth1 con-name lab ipv4.method manual ipv4.addresses 192.168.56.20/24 ipv6.method disabled
sudo nmcli connection up lab
```

**Check, UNTESTED.** On the attacker:

```
ping -c 3 192.168.56.10          # answers in under 2 ms
ip route get 192.168.56.10       # must name eth1, not the NAT adapter
```

## 4. Software, on both VMs

**UNTESTED** package commands (the Python steps were tested):

```
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git make build-essential curl iproute2 nftables openssh-server
curl -LsSf https://astral.sh/uv/install.sh | sh      # official installer of uv; read it first if you prefer
uv python install 3.11
```

The project needs Python 3.11, which neither system ships any more. `uv` installs it without touching the system Python.

Get the project from GitHub while the NAT adapter is still on (a private repository needs an access token or an SSH key on the VM):

```
git clone https://github.com/<account>/<repository>.git netsec && cd netsec
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
make check-upto N=8
```

Later changes need NAT switched on again for a moment (`git pull`), or copy the files with `scp` from the other VM.

### OpenSSL

`openssl version` must show 3.5 or newer. Ubuntu 26.04 ships 3.5 and Kali ships 3.6, so normally nothing needs building. Test it:

```
openssl list -kem-algorithms | grep X25519MLKEM768
```

On an older system (Ubuntu 24.04 has 3.0) build it into `/opt`. The script checks the official SHA-256 and leaves the
system library alone:

```
sudo bash testbed/build_openssl.sh 3.5.10
export LIBCRYPTO=/opt/openssl-3.5/lib64/libcrypto.so.3
```

Take a snapshot now, **UNTESTED**, on the host: `VBoxManage snapshot gw take clean` and the same for `attacker`.

## 5. Isolate the lab

Before any experiment, switch the NAT adapter off. **UNTESTED**, on the host:

```
VBoxManage controlvm gw setlinkstate1 off
VBoxManage controlvm attacker setlinkstate1 off
```

As a second barrier, load the firewall on both VMs. It allows only loopback and the lab network:

```
sudo nft -f testbed/lab-firewall.nft
sudo nft delete table inet rotation_lab     # removes it again
```

Check that `ping -c 1 192.168.56.10` works and `ping -c 1 1.1.1.1` fails.

## 6. Emulate the link

**UNTESTED** (see section 10). Each side delays what it sends, so run this on **both** VMs with the lab interface name. The defaults equal the simulator's link:

```
sudo bash testbed/netem.sh set enp0s8 10ms 1ms 0.1%
sudo bash testbed/netem.sh show enp0s8
sudo bash testbed/netem.sh reset enp0s8
```

The script refuses the interface that carries the default route. The setting is lost at reboot, which is intended. To make it
permanent, call the script from a systemd unit that runs once after `network-online.target`.

## 7. Run the agents

**On gw**, by hand:

```
taskset -c 0 .venv/bin/python testbed/gateway_agent.py --listen 192.168.56.10
```

Or as a service. Edit user, paths and `LIBCRYPTO` in the file first. **UNTESTED** beyond `systemd-analyze verify`:

```
sudo cp testbed/rotation-gateway.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl start rotation-gateway
journalctl -u rotation-gateway -f
```

**On attacker**, the smoke test and one full scenario (client and closed-loop adversary run together):

```
.venv/bin/python testbed/client_agent.py --gateway 192.168.56.10 --hours 6
.venv/bin/python testbed/client_agent.py --gateway 192.168.56.10 --policy bbkr --regime hybrid --influence 1 --lag 300 --hours 48 --output scenario.json
```

The gateway runs the project's own policy code and answers with real key exchanges. The client replays a simulated
session at high speed. `same_rotation_times` must be `true`: the real gateway took exactly the simulator's
decisions. Compare `median_latency_s_testbed` with `median_latency_s_simulated`.

**Console.** It listens on localhost of gw. From the host, tunnel to it (**UNTESTED**), then open http://127.0.0.1:8501:

```
make console                                         # on gw
ssh -L 8501:127.0.0.1:8501 lab@192.168.56.10         # on the host
```

## 8. Measure rotation cost

1. Close other programs. Where the VM offers it, fix the clock: `sudo cpupower frequency-set -g performance` (**UNTESTED**;
   most VMs do not expose this, so set it on the host).
2. Run without `netem` for CPU cost, then again with it for latency.
3. Pin the client as well:

```
taskset -c 0 .venv/bin/python testbed/measure.py --gateway 192.168.56.10 --repetitions 2000 --output results/testbed
```

The script warms up with 200 rotations, alternates the regimes in blocks of 100, and needs at least 1000 repetitions per regime.
Latency is 1.5 round trips on the client's monotonic clock, so the clocks of the two VMs are never compared. It writes
`samples.csv` and `summary.json` (median and quartiles).

4. Feed the result back and check everything again:

```
.venv/bin/python testbed/apply_measurements.py results/testbed/summary.json           # shows the change
.venv/bin/python testbed/apply_measurements.py results/testbed/summary.json --write   # applies it
make check
```

Only the `measured` section of `configs/calibration.yaml` changes. It feeds the sensitivity run "measured_costs"; the main
results keep the published figures. Repeat that run with `.venv/bin/python scripts/run_all.py --stage sensitivity`.

## 9. Collect, reset, remove

```
sha256sum results/testbed/* > results/testbed/SHA256SUMS
scp -r lab@192.168.56.20:netsec/results/testbed .            # UNTESTED, on the host
(cd testbed && sha256sum -c <(sed 's#results/testbed/##' SHA256SUMS))
```

Reset a VM with `VBoxManage snapshot gw restore clean` while it is switched off (**UNTESTED**). To clean up by hand: stop the
service, `sudo bash testbed/netem.sh reset <interface>`, and delete the nftables table.

| Problem | Cause and fix |
|---|---|
| No internet during setup | Adapter 1 is off or the firewall is loaded: `setlinkstate1 on`, delete the table |
| Names do not resolve | `resolvectl status`; restart `systemd-resolved`, or switch adapter 1 off and on |
| VMs cannot ping each other | Both second adapters must use the same host-only network; compare `ip -br addr` with section 1 |
| `outside the lab network` | The agents accept only 192.168.56.0/24 and loopback, on purpose |
| `OpenSSL 3.5 or newer is needed` | Set `LIBCRYPTO`; as a service, check the `Environment` line |
| `Address already in use` | An agent is still running: `ss -ltnp \| grep 9443` |
| Latency far above 1.5 round trips | `netem` loss causes TCP retransmissions; compare medians, not means |
| Clocks differ between VMs | Harmless: no measurement compares them |
| `Operation not permitted` | `tc` and `nft` need `sudo` |

## 10. What was run here

`tests/test_testbed.py` repeats the tested parts wherever OpenSSL 3.5 is available.

| Item | Status |
|---|---|
| Key exchange in both regimes, share sizes, equal secrets | tested |
| Gateway and client agents, full scenario, equal rotation times | tested on loopback |
| `measure.py`, 1000 repetitions; `apply_measurements.py` | tested on loopback |
| OpenSSL 3.5.10 from the official source in `/opt` | `testbed/build_openssl.sh` ran to the end: checksum verified, hybrid group available |
| `lab-firewall.nft` loads, reloads and is removed | tested in a separate network namespace |
| `rotation-gateway.service` | checked with `systemd-analyze verify` only |
| `netem.sh` | **UNTESTED** beyond `shellcheck`: the container kernel has no `netem` module |
| Every step marked UNTESTED | not run |

## 11. Sources (accessed 2026-12-25)

- VirtualBox manual, networking chapter: https://docs.oracle.com/en/virtualization/virtualbox/7.0/user/networkingdetails.html
- VBoxManage reference: https://manpages.ubuntu.com/manpages/questing/man1/vboxmanage.1.html
- Netplan examples: https://netplan.readthedocs.io/en/latest/examples/
- OpenSSL 3.5 in Ubuntu 26.04: https://ubuntu.com/security/notices/USN-8847-1
- OpenSSL in Kali: https://www.kali.org/tools/openssl/
- OpenSSL releases: https://github.com/openssl/openssl/releases
- Not checked against a source page: `controlvm setlinkstate`, `nmcli`, `cpupower` and `resolvectl` commands (written from general knowledge).
