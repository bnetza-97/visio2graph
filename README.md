# visio2graph

Rule-based conversion of Visio network diagrams into a consolidated, typed graph
(devices, links, ports, port-channels, IP addresses, subnets, VLANs, areas, firewall flows) for Neo4j.

Everything that depends on how a diagram is drawn - stencil names, colours,
label placement, naming conventions - is configuration, not code, and can be adapted in the review page
without editing a file.

**New here? Read [docs/USAGE.md](docs/USAGE.md)**: from a folder of Visio files to a reviewed graph, step by step.
This README is the reference.

## Install

    pip install .            # needs Python 3.9+ and PyYAML
    pip install .[neo4j]     # optional: direct push into Neo4j

Or run without installing: `python3 -m visio2graph ...` from this folder (needs only PyYAML).

## See it on the examples

    python3 -m visio2graph review examples/diagrams -o demo -c examples/demo.yaml

Open **http://127.0.0.1:8765/** in a browser; stop with Ctrl+C. What to try there:
[docs/USAGE.md](docs/USAGE.md#2-first-run-ten-minutes).

## Use

    visio2graph inspect  diagrams/                 # what stencils, colours, data fields exist?
    visio2graph convert  diagrams/ -o out          # folder or files; all pages; all files merged
    visio2graph review   diagrams/ -o out          # local web UI on http://127.0.0.1:8765
    visio2graph init-config my_rules.yaml          # commented copy of all defaults
    visio2graph convert  diagrams/ -o out -c examples/cases/cisco_ports.yaml --llm
    visio2graph convert  diagrams/ -o out --link-data latency.csv    # add measured values to links
    visio2graph push out --uri bolt://localhost:7687 --password ...

Output folder:

| file | content |
|---|---|
| `graph.json`, `graph.graphml` | neutral graph |
| `neo4j/import.cypher` | idempotent MERGE script (`cypher-shell -f` or paste into Browser) |
| `neo4j/nodes_*.csv`, `rels_*.csv` | same data as tables |
| `report.html` | the review page, read-only: drawing overlay, re-arrangeable graph view, all data as tables, context (see "Review page") |
| `review.csv` | everything the rules were unsure about |
| `overrides.json` | your corrections of single shapes (written by the review page, applied on every run) |
| `review_config.yaml` | settings and rules you made in the review page: an ordinary config file, used again by `convert` and `review` with the same `-o`, reusable elsewhere with `-c` |
| `llm_overrides.json` | cached LLM answers, if the hook is enabled |

## Graph model

    (Device {name,type,tier,x,y,width,height,page,ips,vendor,model,serial,os_version,asn,vrf,...})
    (Device)-[:CONNECTED_TO {a_interface,a_ip,b_interface,b_ip,cidrs,vlans,trunk,speed_mbps,media,cost,protocols,lag,lag_size,type,confidence,...}]->(Device)
    (Device)-[:FLOW {services,action,directed}]->(Device)               arrows with a service / action: firewall rules, data flows
    (Device)-[:HAS_INTERFACE]->(Interface {name,kind,speed_mbps,vlan,zone})-[:LINKED_TO]->(Interface)
    (Interface)-[:MEMBER_OF]->(Interface {kind:'port-channel'}),  (Interface)-[:SUBINTERFACE_OF]->(Interface)
    crypto gateways:  CONNECTED_TO {a_side|b_side: red|black, a_side_by, security_domain},  Interface {side},
                      Device {security_domain: red|black|mixed|boundary, crypto_layer, black_links, red_links}
    undrawn links:    CONNECTED_TO {via_reference: "<bubble content>", reference_members, sources: [both halves]}
    (Device|Interface)-[:HAS_IP {role}]->(IPAddress {address,address_int,version,prefixlen,network,scope,private,vlan,role,virtual,derived,derived_by,derived_from})
    (IPAddress)-[:IN_SUBNET]->(Subnet {cidr,network,prefixlen,netmask,size,first_int,last_int,vlan,name,gateway})
    (Vlan {id,name})-[:HAS_SUBNET]->(Subnet),  (Interface|IPAddress)-[:IN_VLAN]->(Vlan),  (Device)-[:HAS_VLAN]->(Vlan)
    (Device)-[:IN_ZONE]->(Zone {name,type,cidrs,vlans,asn,ospf_areas,color,x,y,width,height})-[:PART_OF]->(Zone)
    (Device)-[:CONNECTED_TO]->(Zone)             a link drawn to an area box ("this switch serves that user area")
    (Segment)-[:CONNECTED_TO]->(Device)          shared lines / bubbles whose meaning stayed open (see below)
    (Device)-[:SHOWN_ON {shape,x,y,width,height}]->(Page {name,width,height})-[:PAGE_OF]->(Diagram)

Ids are stable, so re-importing after a re-run updates instead of duplicating: `dev:<name>` for named
devices, `dev:<file>#<page>#<shape>` for nameless ones. Every device and link carries `confidence` and `sources`.

**Values are stored typed, not as text**: VLAN ids, AS numbers, costs and prefix lengths are integers,
speeds are Mbit/s (`10G` -> 10000), VLAN lists are integer lists (`10,20,30-33` expanded), MAC addresses
are canonical, addresses carry an integer form for range queries, flags are booleans:

    MATCH (i:IPAddress) WHERE i.address_int >= 167837696 AND i.address_int <= 167903231 RETURN i.address   // 10.1.0.0/16
    MATCH (a)-[l:CONNECTED_TO]->(b) WHERE l.speed_mbps < 1000 OR 20 IN l.vlans RETURN a.name, b.name
    MATCH (d:Device)-[:HAS_INTERFACE]->(p)-[:HAS_IP]->(i) WHERE i.vlan = 20 AND i.virtual IS NULL RETURN d.name, p.name, i.address

`Key: value` lines and Visio Shape Data go through `field_keys` (config) into typed fields: `Model`, `S/N`,
`IOS`, `Mgmt`, `Lo0`, `Router-ID`, `ASN`, `VRF`, `MAC`, `Rack`, `Location`, `Role` ... - add your own keys there.

## Addresses

- **Several addresses per device**: every line of a caption is read on its own. `Gi0/0 10.0.0.1/30`,
  `Vlan20: .11`, `inside 192.168.1.1/24`, `Mgmt: .5`, `VLAN 30 VIP .3` give five addresses, each with its
  port, VLAN, role and virtual flag. `Gateway:` / `Mask:` lines never become device addresses.
- **Shortened addresses** (`.254`, `.20.1`) are completed from what the drawing declares, most specific first:
  the VLAN named on the same line or implied by the port (`Gi0/3.20`, `Vlan20`) -> the text colour, if colours
  are keyed to networks -> an area box named like the role word (`dmz .1`) -> the subnet written on the link
  (also on the other half of a link drawn in two pieces) -> the line colour -> the device's own networks ->
  the surrounding area boxes -> the notes / address plan of the page -> of the file (`context.scope`).
- **Notes and tables** anywhere on a page are read as context: `VLAN 20 NetAdmin 10.1.20.0/24`,
  `P2P links: 172.16.1.x /30` (an address pool; completed addresses get their own /30), `Mgmt 10.9.0.0/24`.
- **Colour keys**: a VLAN table or legend written in colours teaches what each colour means; a caption or a
  single line in that colour is resolved accordingly. Conventions that are not explained in the drawing can be
  declared in the config (`color_keys`).
- If a short address fits several networks and nothing says which, it is **reported, not guessed**
  (`ambiguous-address`); `derived_by` / `derived_from` on every completed address say where it came from.

## Bubbles, loose ends, sloppy drawings

- **Connection bubbles** stand for links that were not drawn: a small circle (or an on-/off-page reference
  shape) with a number, letters or both beside a device; every other bubble with the same content is the other
  end. They are recovered as ordinary links, with the port and address written next to each bubble:
  - a bubble needs no line: beside, touching or overlapping a device is enough (a short stub line works too);
    an empty circle with a text box laid over it, or circle and text grouped, count as well
  - content is compared exactly as written: `a` is not `A` (`references.case_sensitive`)
  - numbering usually restarts per page, so bubbles pair up within their page first; one that is alone on its
    page pairs with lone ones on other pages (`references.scope: auto | page | file | global`)
  - three or more equal bubbles: a link between every two of the devices, or a star, or one shared `Segment`
    (`references.multi: mesh | star | segment`) - reported as `reference-group` so you can check the reading
  - a bubble without a partner is reported (`unmatched-reference`); a circle of device size with its own links
    is a device, not a bubble
- **Lines that stop short** of a symbol are extended in their own direction to the device they point at
  (`edges.extend_loose_ends`); such ends are marked `how: aimed` and get a lower confidence.
- **Positions do not have to be tidy.** Nothing depends on a grid or alignment; captions are matched by
  scored distance, jointly per page. The original position of every device and area is stored (`x`, `y`,
  `width`, `height` in inches from the lower left corner of its page, per page in `SHOWN_ON`).

## Ports on links

Port names are the main link label in most physical diagrams. How they are handled:

- **Recognised spellings** (config `extractors`): `GigabitEthernet1/0/1`, `Gi1/0/1`, `Gig 0/1`, `G0/1`, `GE1/2`,
  `Te1/1/1`, `Fa0/24`, `f0/1`, `Eth1/1`, `E1/1`, `Po10`, `Port-channel10`, `Se0/0/0`, `Lo0`, `mgmt0`, `Hu1/0/49`,
  Juniper `ge-0/0/1`, `ae0`, Linux/firewall `eth0`, `ens192`, `port1`, `vmnic0`, and bare `1/0/24`.
  Plain words such as `E1`, `S1`, `SW1`, `Server 2` are not ports.
- **One spelling per port** (config `interfaces.aliases`): all of the above are normalised (`G0/1` -> `Gi0/1`),
  so the same port drawn on two pages becomes one `Interface` node.
- **A label naming only a port (or a host octet like `.254`) always belongs to one end of a link** - the nearer
  end - never to the device as a name and never to the middle. If two lines are equally near, the end that
  has no port yet is preferred, so twin parallel links each keep their own pair.
- **Two names on the connector itself** (`Gi1/0/1 - Gi0/1`) are split over the ends in reading order
  (`edges.text_interface_order`: `reading`, `begin_end` or `none`); the link is marked `interface_order_guessed`.
- **One name dead centre** stays a property of the link (`interfaces`), e.g. a port-channel name.
- **Port-channels**: `Po1`, `Po3 (G3/0-1)`, `LACP` on or next to parallel lines bundles them (`lag`, `lag_size`);
  the port-channel exists as an `Interface` on both devices with its member ports (`MEMBER_OF`).
- **Sub-interfaces and SVIs**: `Gi0/3.20`, `Vlan20` become interfaces of their own kind, tied to their VLAN and
  parent port. Port speed follows from the port name (`Gi` 1000, `Te` 10000 ...) unless the link states one.

## Devices without names

Nothing requires a host name. A device with no caption keeps its type, links, ports and addresses, is
identified by its shape (`dev:<file>#<page>#<shape>`), and is merged with its other drawings through a shared
IP address if it has one. Nameless devices are not reported unless `review.flag_unnamed: true`.
A caption used by several shapes on one page ("Distribution" under four switches) is treated as a caption,
not an identity: those shapes stay separate devices.

## How it decides

1. **Read** the file losslessly: every shape with stencil name, text, Shape Data, colours, layers,
   absolute position (group nesting, rotation, flips and master inheritance resolved), glue records.
2. **Units**: hand-made groups that contain connectors or stencil shapes are opened up; other groups are one object.
3. **Roles** (`role_rules`): node / edge / bus / container / label / ignore. `auto` = decided by whether anything
   connects to it. A box titled "Legend" and everything in it is ignored.
4. **Links**: glue first; unglued ends snap to the nearest device (a background box never wins over the
   device inside it); an end on another line makes a junction; an end on the border of an area links to the area.
5. **Shared lines** (a bar with drops, lines meeting lines, a line drawn through a switch symbol) are merged
   into one segment. Exactly one switch on it: everything on it is plugged into that switch. Exactly two things
   on it: it was one link drawn in pieces. Otherwise it stays a `Segment` node.
6. **Types** (`type_rules`, `link_rules`): by stencil name, Visio's built-in ShapeType data, picture hash,
   colour, text conventions.
7. **Text** (`extractors`): IPs, CIDRs, masks, gateways, partial octets, VLANs, ports, speeds - add your own.
   `Gateway:10.1.1.1` and a mask on its own line are never taken for a device address.
8. **Loose text** (`labels`): every free text is scored against nearby devices, link ends, links and areas.
   Captions and devices are paired jointly (one caption per device), and each page's habit - captions
   below, above or beside the symbol - is learned from the clear cases and applied to the unclear ones.
9. **Areas**: geometric containment gives zones and their nesting; text inside an area describes the area.
10. **Context**: notes, VLAN tables and colour keys of the page and file are collected, then every shortened
    address is completed from them (see "Addresses"); parallel lines are bundled; link kinds are decided.
11. **Merge** (`merge`): the same device on several pages / files becomes one node (by name, then shared IP).

Anything uncertain gets a review item instead of a silent guess.

## Application cases

`examples/cases/` holds one small config per drawing style, each tested (see below). Start from the closest one.

| case | drawing style | what the config adds to the defaults |
|---|---|---|
| `cisco_ports.yaml` | physical Cisco-style diagrams: port names on link ends, many nameless switches | order of port pairs, spanning-tree remarks as link-end properties, dashed = standby |
| `campus_captions.yaml` | hand-drawn campus overview: icons without text, building names as loose captions, subnets on links, user areas, DMZ / data-centre bars | layer captions ignored, stencil -> device role mapping, area typing |
| `branch_addressing.yaml` | site designs: caption blocks with address / mask / gateway, site boxes with subnets, nested department boxes, shared lines to switches | area typing by border colour and content |
| `plain_boxes.yaml` | no stencils at all: rectangles with text (e.g. exports of discovery tools) | device kind from model numbers in the text |
| `bubbles_and_crypto.yaml` | uplinks marked with bubbles instead of lines; crypto gateways between red and black networks | the switches for bubble matching (case, page scope, three or more) and for red / black words, colours and port counts |
| `mixed_enterprise.yaml` | everything at once: stencils and plain boxes, full and shortened addresses, coloured VLAN table, port-channels, bubbles, a second page | device kind for plain boxes from the naming habit; how to declare private colour conventions |

`examples/diagrams/` contains the seven Visio files written for this project: `cisco_ports.vsdx`, `branch_wan.vsdx`,
`enterprise_lab.vsdx` (a published lab design re-drawn untidily, with its documented addresses as the right answer),
`policy_routing.vsdx` (firewall zones and rules as arrows; OSPF areas, AS, loopbacks, costs, IPv6, a /31),
`bubble_campus.vsdx` (23 of 25 links exist only as bubbles, in seven ways of drawing a bubble, on two pages),
`crypto_sites.vsdx` (five L2 / L3 crypto gateways, each telling red from black in a different way, plus two wiring
mistakes) and `mixed_styles.vsdx` (ten devices, no two drawn the same way).
`examples/demo.yaml` is for looking at all seven at once: they are unrelated networks, so nothing is joined across files.
`examples/data/lab_link_metrics.csv` shows the format for values from outside the drawing.

## Drawn differently

Diagrams made by hand rarely stick to one stencil set. What is understood without configuration:

| drawn as | read as |
|---|---|
| a stencil shape of any vendor | device; kind from words in the stencil name, English or German (`Router`, `Wolke`, `Drucker`, `Brandmauer`, `WLAN Access Point` ...) |
| a stencil shape nobody has a rule for (product icons, own stencils) | still a device, kind `unknown`, listed for review; without text it is shown by its stencil name |
| plain rectangle / rounded box / circle with a name | device, as soon as a line ends on it; kind from the name (`fw-`, `sw-`, `rtr-`, `srv-`, `nas`, `ap-`, `pc-` ...) |
| pasted picture, with or without a loose caption | device |
| several shapes grouped into a symbol | one device; lines glued to one of its parts count for the whole |
| connector, plain line, bent line, line not glued, line too short | link (`how_a` / `how_b` say how each end was found) |
| a block arrow (2-D shape) laid between two symbols | link along its long axis |
| the lightning-shaped "Comm-link" | link of type `wireless` |
| Visio container / list | area; membership is taken from the file, not guessed from positions |
| Visio callout | text for exactly the shape it is attached to, wherever it stands |
| coloured box around things, or a box named like a network / place around one thing | area |
| shapes on a layer that is switched to invisible | ignored (rule `hidden-layer`, can be disabled) |

For house styles beyond that, `visio2graph inspect` lists the stencils, fills and line styles of your files; a rule per
unknown stencil or naming habit goes into your own YAML (see `examples/cases/`).

## Crypto gateways: red and black

Encryptors such as a SINA L3 Box (IP) or L2 Box (Ethernet) have one interface towards the open, "black" network and
up to three towards protected, "red" networks. They are recognised by stencil name or by what is written on the
symbol (`SINA`, `Kryptobox`, `Encryptor`, `TACLANE`, `KG-175` ..., whatever icon was used; `SINA Management` and
`SINA Workstation` are not gateways). For each of their links the side is decided from, in this order:

1. a word at the link end or on the link: `eth0 schwarz`, `rot`, `red`, `black`, `plaintext` ...
2. the colour of the line: red = red side; where a box has red lines, its dark lines are the black side
3. the other end: WAN / cloud / internet = black, another crypto gateway = black, an area named red or black
4. elimination: one black interface, the rest red (`crypto.black_ports`, `crypto.red_ports`)

Stored: `a_side` / `b_side` and how it was decided on the link, `side` on the interface, `crypto_layer` (2 or 3) and the
counts on the device. Every device then gets its `security_domain`: red or black if it is wired to that side of a
gateway without another gateway in between. Reported for review: a gateway with more black or red links than it
has ports, a link whose side cannot be told, and devices that are reachable from a red *and* a black interface
without passing a gateway (`mixed-domain`: a patch cable past the encryptor, or nested protection levels).
An area name (`INSIDE`, `OUTSIDE`, `rotes Netz`) decides only in files that contain a crypto gateway.

    MATCH (d:Device {security_domain: 'red'})-[l:CONNECTED_TO]-(x:Device {security_domain: 'black'}) RETURN d.name, x.name   // must be empty
    MATCH (c:Device {type: 'crypto_gateway'})-[:HAS_INTERFACE]->(i {side: 'black'}) RETURN c.name, c.crypto_layer, i.name

## Firewalls, routing, switching

| drawn | stored |
|---|---|
| arrow with `tcp/443`, `permit`, `deny any`, `ssh` | `FLOW` relationship with `services`, `action`, direction of the arrow |
| box named `DMZ`, `INSIDE`, `OUTSIDE`, `Trust` ... | `Zone {type: security_zone}`; `ethernet1/2 dmz .1` gives the interface its zone and the address its subnet |
| box named `OSPF Area 0`, `AS 64512` | `Zone {type: ospf_area / autonomous_system}` with `ospf_areas` / `asn` |
| `cost 10`, `OSPF`, `eBGP`, `IKEv2 IPsec`, `10G fibre`, `Trunk`, `Vlans 20-60` on a line | `cost`, `protocols`, `speed_mbps`, `media`, `trunk`, `vlans`; tunnels and peer-links get their own `type` |
| `HSRP VIP 10.1.20.3` | address with `virtual: true`, `role: vip` |

Link kinds and what makes an arrow a flow are `link_rules` in the config; `rel:` there sets the relationship type.

## Writing rules

Run `inspect`, then put only your differences in a YAML file:

```yaml
type_rules_prepend:                     # checked before the built-in rules
  - {name: our-core, when: {master: "^C9[35]00"}, set: {type: switch}}
  - {name: fw-icon,  when: {image: "^511b0f"},    set: {type: firewall}}     # picture hash from inspect
  - {name: dmz-box,  when: {role: container, fill_name: red}, set: {type: dmz}}
role_rules_prepend:
  - {name: notes-layer, when: {layers: "^notes$"}, set: {role: ignore}}
link_rules:
  - {name: dashed-is-backup, when: {line_pattern: {gte: 2}}, set: {type: backup}}
extractors_append:
  - {name: rack, kind: rack, property: racks, pattern: "\\brack\\s?(\\w+)"}
disable_extractors: [port-number]      # switch a built-in pattern or rule off by name
labels: {max_distance: 0.8, affinity: {ip: {node: 0.3}}}
merge: {scope: file}
```

All features and options are documented in `visio2graph/default_config.yaml`.

## Corrections and the LLM hook

- Review page: click a shape, set role / type / name / "belongs to" or add properties (`latency_ms = 12.5`),
  save. Stored per shape in `overrides.json` and applied on every run.
- `llm.enabled: true` sends only unresolved items (unknown device kinds, ambiguous texts) as compact JSON to
  `provider: command` (any program: JSON on stdin, JSON on stdout), `python` (`module:function`) or `anthropic`
  (set `llm.model`, key in `ANTHROPIC_API_KEY`). Answers outside the offered choices are discarded, results are
  cached, marked `source: llm`, and your own corrections always win.

## Review page

`visio2graph review ...` (editable) and `report.html` (read-only) are the same page:

- **Drawing**: every page as it was interpreted - devices coloured by kind, links, flows with arrow heads,
  bubbles, notes boxes, which loose text went where, the port / address stored for each link end. Texts are placed
  where they cover neither each other nor another link, as far as the page leaves room.
- **Graph**: the result, with a choice of layout. *As drawn* uses the stored positions. *Force-based* untangles.
  *Hierarchical* puts the WAN / perimeter on top and counts hops downwards (or levels by kind of device,
  `visualization.tiers`); any device can be made the top. *Weight-based* places devices so that distance follows
  a numeric link property - `cost`, `speed_mbps`, `lag_size`, or anything added later such as `latency_ms`;
  whether a low or a high value means "close" is `visualization.weights`. Devices can be dragged.
  Show one page or everything (networks without a connection are laid out separately); label links with ports,
  addresses or the weight.
- **Search, zoom, panel**: the search box covers all pages, Enter / Shift+Enter go to the next / previous hit;
  **+**, **−**, **Fit** or the mouse wheel zoom; the border of the side panel can be dragged; the legend below the
  picture lists what the page shows.
- **Selection**: how the shape was read and what is stored for it, each value with its type; all addresses of
  a device with port, VLAN, role and what they were completed from; ports with kind, speed, bundle, peer.
- **Review**: the remarks of the conversion, filterable by kind, each with a line on what to do about it.
- **Data**: devices, links, flows, ports, addresses, subnets, VLANs, areas as tables. The search box filters
  the tables and highlights matches in both views.
- **Context**: VLAN table, networks from notes, colour keys (learned or configured), and a count of how the
  addresses were completed.
- **Rules** (editable mode): settings as form controls, your own rules, every rule that decided something with
  its number of shapes, and the saved file as text.

Adapting the conversion in the page, without editing files:

| you want to | in the page |
|---|---|
| correct one shape (role, kind, name, what a text belongs to, where a line end leads, the network of a short address, extra properties) | Selection › form |
| apply a correction to all similar shapes (same stencil, stencil word, fill colour, outline, text pattern, layer, line colour or dash pattern; in all drawings, one file or one page) | Selection › *Make it a rule*, with a preview of what it catches |
| say what a text or line colour means (VLAN, network, name) | Selection › *This text / line colour has a meaning* |
| stop listing a remark that is fine | Review › *accept as it is* |
| skip pages, decide when equal names mean the same device, scope of address plans and bubbles, snap and caption distances, crypto port counts | Rules › settings |
| see what a rule decided; switch a built-in rule off | Rules › *Rules at work* |
| anything else the config can express | Rules › *Advanced* (checked before it is saved) |

Single-shape corrections go to `overrides.json`, everything else to `review_config.yaml`. A change that cannot be
applied (bad pattern, misspelt section, value out of range) is refused with a message and nothing is saved.
The page only accepts changes from itself (a token per server start, requests under a foreign host name are refused).

For the database: the original position is always stored; `Device.tier` holds the hierarchy level; weights are
ordinary numeric link properties. `--link-data file.csv` (or `link_data:` in the config) merges measured values
into the links before export - columns `a`, `b` (device names), optionally `a_interface` / `b_interface` to pick
one of several parallel links, every other column becomes a typed property.

## Several pages, several files

- The same name on several pages / files is one device (`merge.scope: global | file | page`), unless the drawings
  contradict each other - another serial number, loopback or management address, the same port with two addresses,
  another bare address under the name. Then they stay separate and `same-name` is reported
  (`merge.on_conflict: split | merge`). A shared address joins a nameless device with another drawing of it, but never
  devices of different kinds (`duplicate-ip`).
- Areas follow the same two settings; the contradiction is two areas of one name whose networks do not overlap.
  A name on several separate boxes of one page is a caption (`repeated-name`), except for zones, OSPF areas, AS, VLANs
  and subnets, whose name is their identity.
- Files that show unrelated networks: `merge.scope: file`.
- Address plans, VLAN tables and colour keys apply to all pages of their file (`context.scope: document | page`),
  never to other files; addresses completed from another page are reported once per page.
- Bubbles pair up within a page first (`references.scope`).
- Pages can be skipped by name (`pages.exclude`, `pages.include`); rules can be limited with `page:` / `file:`.
- Two files with the same name are told apart by their path. One unreadable file does not stop a batch.

## File formats

| format | handling |
|---|---|
| .vsdx .vsdm (and stencils/templates) | parsed directly |
| .vdx | parsed directly |
| .vsd | converted first: `legacy.command` (your tool) -> Visio via COM on Windows (lossless) -> LibreOffice (degraded: stencil names, Shape Data and glue are lost; links rebuilt by proximity, types from text) |

## How it is tested

    python3 -m pytest tests -q            # self-contained; what needs a download, Chrome + Playwright or Neo4j is skipped
    python3 tests/fuzz.py 300 1 your.vsdx # damage copies of a drawing at random; any crash is a bug in the tool
    tests/fetch_corpus.sh                # downloads public files (git and curl, ~80 MB) into tests/corpus; the next run uses them
    eval "$(tests/neo4j_up.sh)"          # starts a throw-away Neo4j in Docker; the next run tests against it
    tests/neo4j_up.sh down               # removes it

| test material | what it shows | result |
|---|---|---|
| 53 files saved by Visio itself (.vsdx/.vsdm; test sets of the `vsdx` library, libvisio, Apache POI) | the reader copes with genuine Visio output | all read; 8 deliberately corrupted fuzzer files are rejected with a per-file error |
| 30 binary .vsd files (libvisio, Apache POI), via LibreOffice | the legacy path runs end to end | all read (2 corrupted fuzzer files rejected) |
| 60 genuine Visio network drawings from 22 public sources (51 .vsdx, 3 .vstx, 6 .vsd: Azure reference architectures, lab and office networks, WAN, homelab, data centre; sources in `tests/real_network.tsv`) | other people's network drawings | all read. 14 of them were compared with the rendered picture by hand (`tests/test_real.py`): the devices, addresses, areas and links checked there are right. Over all 60 files 54 % of the devices get a kind; most of the rest are cloud services and icons without a stencil name, listed as `unknown-type` |
| the same 60 files, the examples and the reader test files loaded into Neo4j 5 and read back | the import | every node, relationship and property value comes back as written; importing twice changes nothing |
| 700 damaged copies of these drawings | robustness | 0 crashes, every output file well-formed |
| a hand-drawn campus diagram made in Visio (858 shapes; github.com/pondzod/homework) | a real, untidy drawing | 60 devices all typed, 21 of 22 access switches paired with their building caption, 27 subnets, user areas, DMZ / data-centre bars resolved; 1 loose connector end reported |
| 14 draw.io diagrams generated from CDP/LLDP captures (nettopo, netdiag), converted to Visio | port labels on both link ends, with a known right answer | links 79/79, port labels 128/128; 98% when half the glue and captions are removed |
| 13 hand-made draw.io network templates (jgraph/drawio), converted to Visio | layouts drawn by people, known right answer for links | links 100% tidy, 99% untidy, 99% with all stencils removed |
| 1,076 stencil names of a current Cisco icon set (github.com/xeeva/Visio-Cisco) | device kinds from icon names | every device icon gets a kind; badges and drawing aids are ignored |
| `enterprise_lab.vsdx`: a documented lab (github.com/briangeis/cisco-enterprise-network) re-drawn with shortened addresses, coloured VLAN table, sub-interfaces, port-channels, bubbles, Shape Data, 2 pages | completion of addresses, typed values, bubbles - against the published address tables | 44 of 44 addresses with the right port and VLAN, 5 of 5 virtual addresses, 34 of 34 links (3 through bubbles, 1 of them across pages), 3 of 3 port-channels with members |
| the same drawing made sloppier (6 variants each): loose texts moved by up to 4 / 8 / 12 / 16 px and 30 / 50 / 70 / 100 % of line ends unglued and pulled back | robustness against bad positioning | addresses 100 / 99.6 / 97.7 / 92.8 % right, links 100 % throughout, no address invented |
| `bubble_campus.vsdx`: two cores, six access switches, firewalls, servers, a WAN page; uplinks only as bubbles (beside the device, on a stub line, overlapping, empty circle + text box, grouped, stencil reference shapes) | links that are not drawn | 25 of 25 links with both ports; `a`/`A` kept apart; page 2 reuses `1` and `2`; one link across pages; the lone bubble reported |
| the same with every bubble and caption moved by up to 4 / 8 / 12 px (8 variants each) | bubbles placed carelessly | links 100 % throughout; both ports right 100 / 98 / 96 % |
| `crypto_sites.vsdx` | crypto gateways drawn with a server icon, a firewall icon and plain boxes | 5 of 5 recognised with their layer; 14 of 14 link sides (by colour, word, other end, area name, elimination); 20 of 20 security domains; both planted mistakes reported |
| `mixed_styles.vsdx` | pictures, plain boxes, a circle, a grouped symbol, a block arrow, bent / short / unglued lines, callout, Visio container, hidden layer, German stencil names | 10 of 10 devices with the right kind, 10 of 10 links, areas and the callout's address right, the hidden switch absent |
| 287 real Visio documents of a public stencil collection (github.com/bhdicaire/visioStencils: rack views, dashboards, cloud and software architecture) | other people's drawing habits, far from network diagrams | all 287 read and converted without an error |
| stencil names of four generic network icon sets from that collection (190 masters) | device kinds beyond Cisco | 154 get a kind; the 36 left `unknown` are mostly sites, documents, folders and symbols, plus a few devices (tape library, network card, a misspelt scanner) |
| `policy_routing.vsdx` | firewall rules, zones, routing attributes, IPv6, /31 | every flow, zone, field and link-end address as intended |
| `branch_wan.vsdx`, re-drawn from a published design | address / mask / gateway captions, nested areas, shared lines | 30 of 30 devices with the right address, area and kind |
| `cisco_ports.vsdx` | port-label conventions | every link end as intended |
| generated page with 3,600 devices (15,456 shapes) | scale | 4 s to convert; the review page opens it and computes each layout in about a second |
| about 3,000 randomly damaged copies of the examples, the real campus drawing and about 50 real documents (shapes removed or doubled, numbers replaced by `NaN`, `inf`, text, nothing; missing stencils; broken glue; truncated parts; hostile text) | nothing in a file can crash the conversion or corrupt its output | first runs: crashes from non-finite numbers (`NaN`, `inf`), fixed; since then 0 crashes, every output file well-formed |
| 50,000 random captions built from address, port, VLAN and speed fragments | text recognition never fails and never yields an invalid address, VLAN or speed | 2 slips found and fixed (speed 0, VLAN 0) |
| a file with three site pages that all contain `SW1` and `R1`, plus one shared firewall | several networks in one file | 3 + 3 separate devices, the firewall once; with `merge.on_conflict: merge` or `merge.scope: page` as configured |
| the review page as an editor, through its HTTP interface and in Chrome | rules from corrections, settings, switching rules off, colour keys, accepting remarks, refusing broken input | a rule made from one shape types all 3 like it and is used by `convert` afterwards; every bad input is refused with nothing saved |
| review page in headless Chrome | the page itself | no script errors; as-drawn positions match the drawing, the hierarchy runs WAN -> firewall -> routers -> switches -> clients, drawn lengths follow `latency_ms` (correlation > 0.9) |
| every page of the examples and 18 pages of real drawings looked at in the review page, in both views; phone size and dark mode on an example page; the faults found are now measured (`tests/test_page.py`) | what a person sees | link texts stand at their own end and on no other link, unconnected networks do not overlap, long names wrap, search goes through all pages |

The draw.io files state which devices each link joins and which label sits at which end; `tests/drawio2vsdx.py`
turns them into Visio files, optionally removing glue, detaching captions, dropping names and stencils, and
scores the result against that truth. No third-party file is shipped with this project.

## Known limits

- Devices drawn as several *ungrouped* primitives are seen as separate shapes.
- Two drawings of the same physical link on different pages stay two links unless both ends carry port names.
- Two lines drawn exactly on top of each other cannot be told apart; their port labels are kept in consistent
  pairs but may be attributed to the other of the two lines.
- A caption placed far from its symbol with other symbols closer is attached to the wrong one or reported.
- Theme-only colours ("Themed") have no RGB value in the file; use stencil or text rules for those shapes.
- Bubbles are matched by their content only. If a drawing reuses the same content for unrelated links on one
  page, they are joined (and reported as a group of three or more); bubbles in other shapes than circles or
  reference stencils need one rule.
- Red / black: a gateway whose links carry no word, no colour, no telling neighbour and more than one candidate for
  the black side is reported, not decided. Domains follow the drawn wiring; VLAN separation on a shared switch
  is not modelled.
- A short address that fits several declared networks is reported, not resolved, unless a VLAN, a colour key,
  an area or the link says which network is meant. Colour keys only work where the file stores a real colour.
- Meaning that exists only as a picture (a legend made of icons without text, a photo of a table) is not read.
- Free prose ("the uplink to the old core will be removed in Q3") stays text in `description`.
- The overlay in the review page is schematic (boxes and lines), not a rendering of the Visio page.
- The weight-based layout is exact up to about 1,200 devices in view and approximate above.
- Most of the genuine network drawings found publicly show cloud architectures; classic on-premises drawings are fewer,
  and none has connection bubbles or crypto gateways. Those are tested with drawings made for this project only. Expect
  to add a few rules for your own house style - `inspect` and the review page are made for that.
- Circled numbers 1, 2, 3 ... beside arrows are taken for the steps of an explanation, elsewhere for connection bubbles.
  Where the position does not tell, the page is read as bubbles and reported as `maybe-step-numbers`.
- Binary .vsd files read through LibreOffice arrive without stencil names and with their symbols in pieces. The pieces are
  put together again where they overlap; tightly packed or overlapping symbols can still come out as several devices
  or as one. Save such files as .vsdx in Visio if you can.
- Rules made in the review page test one or two properties of a shape (stencil, colour, text pattern ...). Conditions
  that combine more, or new text patterns, are written under *Rules › Advanced*.
- Not verified against a real Visio-COM conversion or a live LLM call. Neo4j was tested with version 5 (Community).
