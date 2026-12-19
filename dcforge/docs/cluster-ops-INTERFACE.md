# cluster-ops interface: what the rack layout must emit

Status: draft 0.1, 7 December 2026. Consumer side of the contract with the rack layout component in `../ref-arch/`.
Basis: `reports/2026-12-07-cluster-management-tooling.md` and `data/features.yaml` (tool facts and sources).

**Worked example.** Snippets use a hypothetical site `site1` with cabinet IDs and per-cabinet contents borrowed from one sd-dc rack layout (256-node HGX B300 cluster: compute cabinets `C01..C34`, IB leaf `L1..L8`, spine `S1..S6`, converged leaf `CV1..CV3`, storage `ST1..ST2`, CPU `CP1..CP3`; 8 nodes per compute cabinet; 4-SU rail-optimised XDR fabric). They illustrate the formats; nothing here is project-specific. Formats below are taken from the cited tool docs; snippets marked *constructed* are assembled from documented fields, not copied from a vendor example.

## 1. Principle

The rack layout is the single design record. It emits **one canonical model** (`site-model.json`, section 3). Every site-setup artefact (section 5) is a pure function of that model. The tools never write back into it; as-built discovery (LLDP, UFM, Redfish inventory) is compared against it (section 6).

Fields fill in over three stages. The model must accept a field being empty until its stage:

| Stage | Who fills it | Examples |
|---|---|---|
| `design` | rack layout generator | racks, U positions, device model, role, port names, cables, IP plan, hostnames |
| `install` | Supermicro / NVIDIA manifests, label scan at receipt | chassis serial, BMC MAC, NIC/DPU MACs, switch base MAC, transceiver serials, initial BMC password **reference** |
| `bringup` | discovery | firmware versions, root-disk WWN, Redfish system ID, licence-key state, as-built LLDP neighbours |

Secrets never appear in the model. A field ending `_ref` holds a pointer to the secret store (e.g. `op://<vault>/<item>/<field>`), never a value.

## 2. Naming

Names are generated, stable, DNS-safe (lower case, `a-z0-9-`), and derived from the rack layout's cabinet identifiers (worked example: `C01..C34`, `L1..L8`, `S1..S6`, `CV1..CV3`, `ST1..ST2`, `CP1..CP3`).

| Object | Pattern | Example |
|---|---|---|
| Site | `<site>` | `site1` |
| Location (pod) | `<site>-p<n>` | `site1-p1` |
| Rack | layout cabinet ID | `C01`, `L3`, `S1` |
| GPU node | `<site>-<rack>-n<slot>`; slot 1..8 bottom-up | `site1-c01-n1` |
| Node BMC | `<node>-bmc` | `site1-c01-n1-bmc` |
| BlueField-3 DPU (if DPU mode) | `<node>-dpu<k>`, BMC `<node>-dpu<k>-bmc` | `site1-c01-n1-dpu1` |
| IB leaf / spine | `<site>-ibl-r<rail>-su<su>` / `<site>-ibs-<nn>` | `site1-ibl-r3-su2`, `site1-ibs-07` |
| Ethernet leaf / spine | `<site>-enl-<nn>` / `<site>-ens-<nn>` | `site1-enl-04` |
| OOB access | `<site>-oob-<rack>` | `site1-oob-c01` |
| Cable | `<site>-<class>-<nnnnn>` printed on both ends | `site1-ib-00421` |

Interface names are **the names the device OS reports**, because LLDP, UFM and NetBox comparisons match on them: Cumulus `swp1..swp64` (and `swp1s0..s1` for splits), `eth0` mgmt; NVOS/IB ports as UFM reports them; host CX-8 `mlx5_0..mlx5_7` and netdev names; Supermicro BMC `bmc`. The device-type definition (section 4) owns the mapping from physical port label to OS name.

## 3. Canonical model (`site-model.json`)

### 3.1 Site, pod, rack

| Field | Type | Stage | Used by |
|---|---|---|---|
| `site.slug`, `site.name`, `site.timezone` | str | design | NetBox, DNS, Ansible group |
| `pod.slug`, `pod.name`, `pod.site` | str | design | NetBox location |
| `rack.name` | str (layout cabinet ID) | design | everything |
| `rack.pod`, `rack.row`, `rack.position` | str/int | design | NetBox, cable lengths |
| `rack.template` | `R1`..`R8` | design | role grouping |
| `rack.u_height` | int (42) | design | NetBox |
| `rack.pdus[]` | {name, model, feed `A..D`, ip?, mac?} | design / install | power sequencing (Q9) |

### 3.2 Device

| Field | Type | Stage | Used by |
|---|---|---|---|
| `name` | str (section 2) | design | all |
| `role` | enum: `gpu-node`, `gpu-node-standby`, `ib-leaf`, `ib-spine`, `en-leaf`, `en-spine`, `en-border-leaf`, `oob-access`, `oob-agg`, `ufm`, `mgmt-node`, `storage-node`, `cpu-node`, `border-router`, `firewall`, `pdu`, `patch-panel` | design | NetBox role, Ansible groups, Slurm partitions |
| `manufacturer`, `model` | str, must match a NetBox device-type slug | design | NetBox, firmware baseline |
| `rack`, `position` (lowest U), `face` | str/int/enum | design | NetBox, install |
| `rail`, `su` | int | design (IB leaves, GPU-node ports) | Slurm topology, UFM, CVT |
| `serial`, `asset_tag` | str | install | NetBox, BMC password lookup, Ironic/MAAS |
| `os` | enum: `cumulus`, `nvos`, `junos`, `fortios`, `ubuntu`, `ufm-appliance`, `vast` | design | ZTP branch, CVT NodeOS |
| `os_version`, `firmware_profile` | str | design | ZTP image, Redfish firmware baseline |
| `bmc.mac`, `bmc.ip`, `bmc.redfish_system_id`, `bmc.protocol` (`redfish`/`ipmi`) | | install / design / bringup / design | Kea, Ironic, MAAS, Metal3, BCM, Ansible |
| `bmc.credential_ref`, `bmc.initial_password_ref` | secret pointer | install | rotation playbook (Supermicro unique per-unit password) |
| `bmc.licence` | {sku: `SFT-DCMS-SINGLE`, key_ref, state} | install / bringup | Redfish firmware, virtual media |
| `boot.mac`, `boot.interface`, `boot.mode` (`pxe`/`uefi-http`/`virtual-media`) | | install / design | Kea, iPXE, Ironic, MAAS, BCM |
| `root_disk` | {wwn? serial? size_gb} | bringup | Ironic `root_device`, MAAS |
| `dpus[]` | {slot, mode `dpu`/`nic`, bmc.mac, bmc.ip, oob_mac, host} | design / install | MAAS `is_dpu`, BFB install, NICo |
| `switch.base_mac`, `switch.mgmt_ip`, `switch.asn`, `switch.loopback` | | install / design | ZTP, NVUE, NetQ |
| `tenant` | str? | operation | stack C only |

### 3.3 Interface / port

| Field | Type | Stage | Notes |
|---|---|---|---|
| `device`, `name` | str | design | OS name (section 2) |
| `label` | str | design | front-panel label if different |
| `type` | NetBox interface type, e.g. `800gbase-x-osfp`, `400gbase-x-qsfp112`, `1000base-t`, `infiniband-xdr` | design | |
| `class` | enum: `ib-compute`, `en-frontend`, `en-storage`, `oob`, `bmc`, `dpu-oob`, `uplink`, `breakout` | design | drives which artefact gets it |
| `parent` / `breakout` | {parent, lane} | design | split ports (`swp1s0`) |
| `mac` | str | install | host NICs, BMC, switch mgmt |
| `mtu`, `mode`, `untagged_vlan`, `tagged_vlans[]`, `vrf` | | design | NVUE, Network Operator |
| `mgmt_only` | bool | design | NetBox |
| `transceiver` | {pn, serial?} | design / install | CVT `Cable-PN`, DOM checks |

### 3.4 Cable

| Field | Type | Stage | Notes |
|---|---|---|---|
| `id` | str (section 2) | design | printed label |
| `a`, `b` | {device, port, termination: `interface`/`frontport`/`rearport`/`powerport`/`consoleport`} | design | |
| `protocol` | enum: `ib`, `ethernet`, `power`, `console` | design | CVT `Protocol` |
| `media` | NetBox cable type, e.g. `smf`, `mmf-om4`, `dac-passive`, `aoc`, `cat6a`, `power` | design | |
| `pn` | part number (cable or transceiver pair) | design | CVT `Cable-PN` |
| `length_m`, `color` | number, str | design | from route length in layout |
| `circuit` / `patch` | path through patch panels (ordered list) | design | CVT Patch sheet |
| `status` | `planned` → `installed` → `connected` → `validated` | lifecycle | NetBox cable status |

### 3.5 IP plan

| Field | Notes |
|---|---|
| `prefixes[]` {prefix, vrf, vlan, role: `oob`, `bmc`, `provisioning`, `mgmt`, `storage`, `tenant`, `loopback`, `p2p`, `ipmi-dpu`; gateway; dhcp_range?} | emitted once per site/pod |
| `ip_addresses[]` {address/len, device, interface, role: `primary`/`oob`/`loopback`, dns_name} | one per assigned interface |
| `vlans[]` {vid, name, group}; `vrfs[]` {name, rd, vni?} | NVUE, NetBox |
| `asns[]` {asn, device} | NVUE BGP unnumbered fabrics |
| `services` {dhcp, dns, ntp, http_boot_url, ztp_url, ufm_url, syslog} | DHCP options, ZTP scripts |

## 4. Device types needed

The NetBox `devicetype-library` has QM9700, SN5600, SN2201, SN4700 and VAST CBox/DBox, but **not** AS-4126GS-NB3RT-LCC, AS-1116CS-TN, Q3400(-RA), SN5610 or VAST EBox (checked 2026-12-06). The sd-dc toolkit must ship these in the library's YAML format (interfaces with OS names, power ports per PSU inlet, console ports, module bays) and use them as the port catalogue for cabling:

```yaml
# constructed; port list to be confirmed against Supermicro and NVIDIA manuals
manufacturer: Supermicro
model: AS-4126GS-NB3RT-LCC
slug: supermicro-as-4126gs-nb3rt-lcc
u_height: 4
is_full_depth: true
airflow: front-to-rear
interfaces:
  - {name: bmc, type: 1000base-t, mgmt_only: true}
  - {name: ib0, label: "CX8-1", type: 800gbase-x-osfp}   # rail 1 .. ib7 = rail 8
  - {name: bf0p0, label: "BF3-1 P1", type: 400gbase-x-qsfp112}
  - {name: bf0p1, label: "BF3-1 P2", type: 400gbase-x-qsfp112}
  - {name: bf1p0, label: "BF3-2 P1", type: 400gbase-x-qsfp112}
  - {name: bf1p1, label: "BF3-2 P2", type: 400gbase-x-qsfp112}
power-ports:   # 4 PSUs x 2 IEC inlets (worked example)
  - {name: PSU1-A, type: iec-60320-c20}
  - {name: PSU1-B, type: iec-60320-c20}
```

## 5. Generated artefacts

| # | Artefact | Consumer | Generated from |
|---|---|---|---|
| 1 | NetBox CSV set (sites, locations, racks, devices, interfaces, MACs, IPs, cables) or `netbox` Terraform | NetBox 4.7 | full model |
| 2 | Ansible inventory (static YAML) and `nb_inventory` config | all playbooks | devices, roles, groups |
| 3 | Kea DHCPv4 config (reservations, ZTP options) | Kea 3.0 | BMC/boot/mgmt MACs and IPs |
| 4 | iPXE per-MAC scripts | HTTP boot server | boot MACs |
| 5 | Cumulus ZTP script + NVUE `startup.yaml` per switch | SN5610, SN4700, SN2201 | switch ports, VLANs, BGP |
| 6 | NVOS ZTP JSON per IB switch | Q3400-RA | IB switches |
| 7 | UFM Cable Validation workbook (Nodes, Links, Patch) | UFM CVT | IB + Ethernet cables |
| 8 | Cumulus PTM `topology.dot` | each Cumulus switch | Ethernet cables |
| 9 | ibdiagnet / UFM expected topology (`.topo`) | ibdiagnet, UFM | IB cables |
| 10 | Bifrost inventory / Ironic node JSON | Ironic | GPU and CPU nodes |
| 11 | MAAS enrolment (CLI script or Terraform) | MAAS 3.8 | nodes, DPUs |
| 12 | Metal3 `BareMetalHost` + Secret stubs | Metal3 | nodes |
| 13 | BCM node definitions (`cmsh` batch) | BCM 11 | nodes, switch ports |
| 14 | Slurm `slurm.conf` node lines + `topology.conf` | Slurm | nodes, SU/leaf map |
| 15 | Prometheus file-SD targets | Prometheus | BMCs, switches, nodes |
| 16 | Cable schedule (CSV/PDF) and labels | installers | cables |

Snippets follow. Example data uses the worked-example identifiers and private documentation addresses.

### 5.1 NetBox import (NetBox 4.7.6 bulk-import columns)

Import order: sites → locations → racks → device types → devices → interfaces (only non-template ones) → MAC addresses → IP addresses → cables.

```csv
# devices.csv
name,role,manufacturer,device_type,serial,asset_tag,status,site,location,rack,position,face,airflow
site1-c01-n1,gpu-node,Supermicro,AS-4126GS-NB3RT-LCC,,,planned,site1,site1-p1,C01,5,front,front-to-rear
site1-ibl-r1-su1,ib-leaf,NVIDIA,Q3400-RA,,,planned,site1,site1-p1,L1,10,rear,rear-to-front
```
```csv
# cables.csv
side_a_site,side_a_device,side_a_type,side_a_name,side_b_site,side_b_device,side_b_type,side_b_name,type,status,label,color,length,length_unit
site1,site1-c01-n1,dcim.interface,ib0,site1,site1-ibl-r1-su1,dcim.interface,p1,smf,planned,site1-ib-00001,yellow,22,m
site1,site1-c01-n1,dcim.interface,bmc,site1,site1-oob-c01,dcim.interface,swp1,cat6a,planned,site1-oob-00001,blue,2,m
```
```csv
# macs.csv (install stage)
mac_address,device,interface,is_primary
7c:c2:55:00:00:01,site1-c01-n1,bmc,true
```
```csv
# ips.csv
address,status,device,interface,is_oob,dns_name
10.100.1.11/22,active,site1-c01-n1,bmc,true,site1-c01-n1-bmc.site1.example
```

### 5.2 Ansible inventory (static, generated)

```yaml
all:
  vars: {site: site1, ntp: [10.100.0.1], http_boot: "http://10.100.0.10"}
  children:
    gpu_nodes:
      children:
        pod1_gpu: {hosts: {site1-c01-n1: {bmc_ip: 10.100.1.11, bmc_cred_ref: "op://<vault>/site1-c01-n1-bmc/password", rack: C01, su: 1}}}
    cumulus:
      children:
        oob_access: {hosts: {site1-oob-c01: {ansible_host: 10.100.0.101}}}
        en_leaf: {hosts: {site1-enl-01: {ansible_host: 10.100.0.121, bgp_asn: 4200000101}}}
    nvos_ib:
      hosts: {site1-ibl-r1-su1: {ansible_host: 10.100.0.201, rail: 1, su: 1}}
```

Once NetBox is live, replace with `netbox.netbox.nb_inventory` (`group_by: [site, location, rack, role, device_type]`, `compose: {ansible_host: primary_ip4}`).

### 5.3 Kea DHCPv4 (reservations and ZTP options)

```json
{"Dhcp4": {
  "option-def": [
    {"name": "cumulus-provision-url", "code": 239, "type": "string", "space": "dhcp4"},
    {"name": "onie-default-url", "code": 114, "type": "string", "space": "dhcp4"}
  ],
  "subnet4": [
    {"id": 100, "subnet": "10.100.0.0/22", "option-data": [{"name": "routers", "data": "10.100.0.1"}],
     "reservations": [
       {"hw-address": "7c:c2:55:00:00:01", "ip-address": "10.100.1.11", "hostname": "site1-c01-n1-bmc"},
       {"hw-address": "9c:05:91:00:00:21", "ip-address": "10.100.0.121", "hostname": "site1-enl-01",
        "option-data": [{"name": "cumulus-provision-url", "data": "http://10.100.0.10/ztp/site1-enl-01.sh"}]},
       {"hw-address": "b8:3f:d2:00:00:31", "ip-address": "10.100.0.201", "hostname": "site1-ibl-r1-su1",
        "boot-file-name": "http://10.100.0.10/ztp/site1-ibl-r1-su1.json"}
     ]}
  ]}}
```
Kea assigns code 114 to `v4-captive-portal`; whether a redefinition is accepted for ONIE `default-url` must be tested (alternative: ONIE `onie-install -z` from a USB or a dnsmasq instance on the OOB VLAN).

### 5.4 iPXE

One file per boot MAC, `http://<boot>/ipxe/<mac-hyphenated>.ipxe`, reached from a common script with `chain http://10.100.0.10/ipxe/${net0/mac:hexhyp}.ipxe`.

### 5.5 Cumulus ZTP script and NVUE startup.yaml

```bash
#!/bin/bash
# CUMULUS-AUTOPROVISIONING
set -e
exec >> /var/log/autoprovision 2>&1
H=$(hostname)
curl -fsS -o /tmp/startup.yaml "http://10.100.0.10/nvue/${H}.yaml"
nv config patch /tmp/startup.yaml
nv config apply -y
exit 0
```
*constructed* (the switch learns its hostname from the DHCP reservation; the script exits non-zero on failure so ZTP retries):
```yaml
- set:
    system: {hostname: site1-enl-01}
    interface:
      swp1: {type: swp, description: "site1-c01-n1 bf0p0", link: {mtu: 9216, state: up}}
      lo: {ip: {address: {10.255.0.21/32: {}}}}
    router: {bgp: {autonomous-system: 4200000101, router-id: 10.255.0.21}}
```

### 5.6 NVOS ZTP JSON (Q3400-RA)

```json
{"ztp": {
  "01-image": {"install": {"url": "http://10.100.0.10/img/nvos-<version>.bin"}},
  "02-startup-file": {"url": "http://10.100.0.10/nvos/site1-ibl-r1-su1.yaml", "clear-config": false},
  "03-connectivity-check": {"ping-hosts": ["10.100.0.10"], "ignore-result": true}
}}
```

### 5.7 UFM Cable Validation Tool workbook (unified P2P template 2.0.1)

Sheet `Nodes`: `NodeName, NodeType, NodeOS, Managed, NodeModel`. Sheet `Links`: `Protocol, A-Node, A-Port, Z-Node, Z-Port, Circuit-ID, Cable-PN`. Port names are as the NOS reports them.

| Protocol | A-Node | A-Port | Z-Node | Z-Port | Circuit-ID | Cable-PN |
|---|---|---|---|---|---|---|
| ib | site1-c01-n1 | mlx5_0/P1 | site1-ibl-r1-su1 | p1 | site1-ib-00001 | (from BOM) |
| ethernet | site1-c01-n1 | bf0p0 | site1-enl-01 | swp1 | site1-en-00001 | (from BOM) |

### 5.8 Cumulus PTM topology.dot

```
graph site1 {
  "site1-enl-01":"swp1" -- "site1-c01-n1":"bf0p0";
  "site1-enl-01":"swp61" -- "site1-ens-01":"swp1";
}
```
One file per switch (its own edges) or one site file; NetQ topology validation takes the same DOT, matched on the LLDP port ID.

### 5.9 Ironic / Bifrost inventory

```json
{"site1-c01-n1": {
  "name": "site1-c01-n1", "driver": "redfish",
  "driver_info": {"redfish_address": "https://10.100.1.11", "redfish_system_id": "/redfish/v1/Systems/1",
                  "redfish_username": "admin", "redfish_password": "<from credential_ref at render time>"},
  "nics": [{"mac": "a0:88:c2:00:00:01"}],
  "properties": {"cpu_arch": "x86_64", "root_device": {"serial": "<install stage>"}},
  "ipv4_address": "10.101.1.11", "ipv4_subnet_mask": "255.255.252.0", "ipv4_gateway": "10.101.0.1"}}
```
Rendered at run time with secrets injected (`op inject`), never committed with passwords.

### 5.10 MAAS enrolment

```sh
maas $PROFILE machines create hostname=site1-c01-n1 architecture=amd64/generic \
  mac_addresses=a0:88:c2:00:00:01 power_type=redfish \
  power_parameters_power_address=10.100.1.11 power_parameters_power_user=admin \
  power_parameters_power_pass="$(op read op://<vault>/site1-c01-n1-bmc/password)"
# BlueField-3 in DPU mode (MAAS 3.7+)
maas $PROFILE machines create hostname=site1-c01-n1-dpu1 architecture=arm64/generic is_dpu=true \
  mac_addresses=<dpu oob mac> power_type=redfish power_parameters_power_address=<dpu bmc ip> ...
```

### 5.11 Metal3 BareMetalHost

```yaml
apiVersion: metal3.io/v1alpha1
kind: BareMetalHost
metadata: {name: site1-c01-n1, namespace: site1, labels: {rack: C01, su: "1"}}
spec:
  bmc: {address: "redfish://10.100.1.11/redfish/v1/Systems/1", credentialsName: site1-c01-n1-bmc}
  bootMACAddress: a0:88:c2:00:00:01
  online: true
```

### 5.12 BCM 11 (cmsh batch)

*constructed* from the BCM 11 provisioning manual (MAC identification, optional switch-port check):
```
device; add physicalnode site1-c01-n1 10.101.1.11
set mac a0:88:c2:00:00:01
interfaces; use bootif; set switchports site1-oob-c01:5; ..
set rack C01; commit
```
Exact attribute names for BMC settings were not in the pages read; verify against the BCM 11 admin manual before use.

### 5.13 Slurm

```
# slurm.conf (generated)
NodeName=site1-c[01-16]-n[1-8] Gres=gpu:b300:8 Feature=pod1,su1 State=UNKNOWN
# topology.conf: rail-optimised fat tree, one switch entry per SU/leaf group
SwitchName=su1 Nodes=site1-c[01-09]-n[1-8]
SwitchName=spine Switches=su[1-4]
```
SU membership comes from the Fabric Design rail/SU map; the generator, not a human, writes these ranges.

### 5.14 Prometheus file-SD

```json
[{"targets": ["10.100.1.11"], "labels": {"job": "redfish", "device": "site1-c01-n1", "rack": "C01", "pod": "site1-p1", "role": "gpu-node"}}]
```

## 6. Validation the generator must run before emitting

| Rule | Failure means |
|---|---|
| Every port in a cable exists in the device type | catalogue or naming mismatch |
| Each port has at most one cable; breakout lanes count | double-booked port |
| Each GPU-node CX-8 port n lands on a rail-n leaf of its SU (layout fabric design) | rail miswire |
| Each BF-3 card lands on its leaf pair (card 1 → kA, card 2 → kB) | converged miswire |
| Every BMC, switch mgmt port and DPU OOB port has an OOB cable and an IP | unreachable device |
| No IP is assigned twice; every IP is inside a declared prefix | IPAM conflict |
| Every MAC is unique (install stage) | manifest error |
| No `_ref` field contains a literal secret | leak |
| Cable length ≤ channel limit for its media (site cabling standard) | unbuildable link |

## 7. Feedback loop (as-built vs design)

| Source | Compared with | Tool |
|---|---|---|
| LLDP on Cumulus | cables with `protocol: ethernet` | PTM / NetQ / Nornir against NetBox |
| UFM / `ibdiagnet -w` | cables with `protocol: ib` | CVT, UFM topology compare |
| Redfish inventory (serial, MACs, firmware) | install-stage fields | Ansible `redfish_info` |
| Kea leases | reservations | netbox-kea plugin |

Mismatches go back to the layout as defects against a cable ID, never as silent edits to the model.

## 8. Open items for the ref-arch side

1. Fix the BlueField-3 role per node (DPU vs NIC mode): it changes the BMC count and the MAAS/NICo path.
2. Confirm host port naming for CX-8 and BF-3 on Ubuntu with DOCA-Host (`mlx5_N` vs netdev names) on one real node.
3. Obtain the Supermicro and NVIDIA shipping-manifest format (serial, BMC MAC, NIC MACs, password label) to define the `install` import.
4. Decide the OOB address plan (one /22 per pod or per site) and the provisioning VLAN.
5. Q3400-RA port naming under NVOS and UFM to fix the `A-Port`/`Z-Port` strings.
