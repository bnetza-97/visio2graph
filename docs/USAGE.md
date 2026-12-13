# Using visio2graph on your own Visio network diagrams

This guide takes you from a folder of Visio files to a reviewed graph in Neo4j. It assumes nothing about how
your diagrams are drawn. You do not have to edit a config file at any point: everything that needs adapting can be
done in the review page, which writes an ordinary config file for you.

**Just want to see it?** In the folder of the tool (the one with `README.md`):

    pip install PyYAML                       # once; often already there
    python3 -m visio2graph review examples/diagrams -o demo -c examples/demo.yaml

Then open **http://127.0.0.1:8765/** in a browser on the same computer. Stop with Ctrl+C in the terminal.
[Section 2](#2-first-run-ten-minutes) explains what you see and how to go on with your own files.

Contents: [1 Install](#1-install) · [2 First run](#2-first-run-ten-minutes) · [3 Pick a starting config](#3-pick-a-starting-config) ·
[4 The review page](#4-the-review-page) · [5 Fixing what is wrong](#5-fixing-what-is-wrong-in-the-page) ·
[6 What each remark means](#6-what-each-remark-means-and-what-to-do) · [7 Where your changes live](#7-where-your-changes-live) ·
[8 Several pages, several networks, many files](#8-several-pages-several-networks-many-files) ·
[9 Bubbles, crypto gateways, short addresses](#9-bubbles-crypto-gateways-short-addresses) · [10 Into Neo4j](#10-into-neo4j) ·
[11 Working through a large stock of drawings](#11-working-through-a-large-stock-of-drawings) ·
[12 When something looks wrong](#12-when-something-looks-wrong) · [13 Limits](#13-what-the-tool-does-not-do)

---

## 1 Install

    pip install .            # in the unzipped folder; needs Python 3.9 or newer, installs PyYAML

Nothing else is required for `.vsdx`, `.vsdm`, `.vstx` and `.vdx`. Old binary `.vsd` files additionally need Microsoft Visio
or LibreOffice on the same computer (they are converted on the fly). Neo4j is only needed for the last step.

Without installing, every command also works from the unzipped folder: write `python3 -m visio2graph` instead of
`visio2graph` (on Windows `py -m visio2graph`). Only PyYAML has to be there. If a command in this guide gives
"command not found", use this form.

## 2 First run (ten minutes)

### The example drawings

    visio2graph review examples/diagrams -o demo -c examples/demo.yaml

After a few seconds the terminal shows `Review page: http://127.0.0.1:8765/`. The browser is not opened
for you: enter that address yourself. You get seven drawings with twelve pages, 132 devices and 141 links, and 17
remarks, some of them about mistakes drawn on purpose. The seven files are unrelated networks; `examples/demo.yaml`
therefore keeps equal names in different files apart. Things to try:

1. Choose `enterprise_lab.vsdx › Main Site` at the top and compare **Drawing** with **Graph**.
2. Click the router `EDGE`: *Selection* lists its ports and addresses and what each short address was completed from.
3. Type `172.16.1.` in the search box and press Enter a few times.
4. Open **Review** and click a remark: the page jumps to the shape.
5. In **Graph**, set *Layout* to *hierarchical* and *Show* to *all pages and files*.

Everything you change goes to the folder `demo/`; delete it to start afresh. The drawings are never changed.

### Your own drawings

Start with **two or three typical drawings**, not the whole stock.

    visio2graph inspect  my_diagrams/                # 1. what is in there?
    visio2graph review   my_diagrams/ -o out         # 2. convert and open the review page

`inspect` changes nothing. Per page it lists the stencils used (with an example text each), fill colours, layers and
Shape Data fields. Look for two things: are your devices stencil shapes with recognisable names, plain boxes, or
pictures? And is there a naming habit (`sw-…`, `fw-…`) the kind of a device can be read from?

`review` converts the files, writes the results to `out/` and serves the review page at `http://127.0.0.1:8765`.
Leave it running while you work; stop it with Ctrl+C. Everything you change in the page is saved in `out/` and is
used again the next time, by `review` and by `convert` alike.

The page can only be reached from the same computer. If the start ends with "Cannot open the review page", port 8765
is taken, often by a `review` that is still running in another terminal. Stop that one, or add `--port 8800` and open
that number instead. If the tool runs on another machine, open a tunnel from yours with
`ssh -L 8765:127.0.0.1:8765 user@machine` and then use the same address. There is no login, so do not use
`--host` to open the page to a network you do not trust.

    visio2graph convert  my_diagrams/ -o out         # the same without the page: just write the results

`out/report.html` is the page as a file: double-click it. It shows the same views but cannot change anything.

`out/` then contains:

| file | what it is |
|---|---|
| `report.html` | the review page as a read-only file you can open or pass on without the tool |
| `graph.json`, `graph.graphml` | the graph in neutral formats |
| `neo4j/import.cypher`, `neo4j/*.csv` | import script and tables for Neo4j |
| `review.csv` | every remark of the conversion as a table |
| `overrides.json` | your corrections of single shapes |
| `review_config.yaml` | the settings and rules you made in the page |

## 3 Pick a starting config

The defaults already handle most drawings. The files in `examples/cases/` are starting points for typical
situations; each is short and commented. Give one or several with `-c` (later ones win):

    visio2graph review my_diagrams/ -o out -c examples/cases/cisco_ports.yaml

| your drawings | start with | what it adds to the defaults |
|---|---|---|
| port names (`Gi1/0/1`) written next to the link ends, devices often without a name | `cisco_ports.yaml` | how port labels are assigned to link ends, dashed lines = redundant links |
| device names as loose captions above / below the symbols, areas for buildings or sites | `campus_captions.yaml` | caption placement, own device kinds (`access_switch`, `core_switch`), area kinds |
| captions with address, mask and gateway; short addresses (`.254`) | `branch_addressing.yaml` | what counts as a site / department area, shared lines |
| no stencils at all: rectangles with text | `plain_boxes.yaml` | device kind from model numbers and names in the text |
| everything mixed, coloured VLAN table, port-channels | `mixed_enterprise.yaml` | device kind from your naming habit, how to state a private colour convention |
| uplinks marked with bubbles; crypto gateways with red / black sides | `bubbles_and_crypto.yaml` | the switches for bubble matching and for red / black words, colours, port counts |

Not sure which one fits? Start without any. The review page shows what is missed, and the fixes you make there
amount to your own config.

The matching drawings are in `examples/diagrams/`; to see one with its config:

    visio2graph review examples/diagrams/cisco_ports.vsdx -o demo_cisco -c examples/cases/cisco_ports.yaml

A misspelt section or a word a setting does not know stops the run with a message that names the allowed ones.

## 4 The review page

At the top: **Drawing | Graph**, the page selector, a search box, *show ignored* (in the Drawing: also show the shapes
that were left out), **Re-run rules** (apply the rules
again, e.g. after editing `out/review_config.yaml` by hand) and counters. The drawings themselves are read when `review`
starts: after changing one in Visio, stop it with Ctrl+C and start it again.

- **Search** looks for names, addresses, ports and VLANs on *all* pages and says how many it found and how many of
  them are on this page. Enter goes to the next one, Shift+Enter to the previous one, changing the page if needed.
- **Move and zoom**: drag the background, scroll or pinch, or use **+**, **−** and **Fit** (everything in view).
- Drag the **border of the right-hand panel** to make it wider, for long tables.
- The **legend** below the picture explains the colours and line styles of the page shown.

- **Drawing** shows each page as it was *interpreted*, as a schematic: devices as boxes coloured by kind, links as
  lines (a filled end = glued in Visio, a hollow end = found by position, an orange end = open), bubbles as
  circles, areas as dashed frames, notes as dotted blue frames, loose texts in dashed boxes with a thin line to what
  they were attached to (orange box: to nothing). Small green boxes at a link end are the port and address
  *stored* for that end. Devices without a name in grey show the name of their stencil. It is not a rendering of
  the Visio page, on purpose: it shows what the tool understood.
- **Graph** shows the result. Drag devices to move them; the options above it:

| option | meaning |
|---|---|
| Layout | *as drawn*; *force-based* (untangled); *hierarchical* (top-down from the WAN, from the selected device, or by kind of device); *weight-based* (distance follows a number on the links, such as `latency_ms`) |
| Show | this page, or all pages and files. With *as drawn* the pages stand side by side; in the other layouts networks without a connection are placed next to each other |
| Labels | ports, addresses, the weight, or names only |
| areas / flows | show or hide area frames and firewall flows |
| Reset | compute the layout again: undoes dragging, shows everything |

The tabs on the right:

| tab | use it to |
|---|---|
| **Selection** | see how the clicked shape was read, what is stored for it, and correct it |
| **Review** | work through what the conversion was unsure about, grouped by kind of remark |
| **Data** | read the result as tables (devices, links, flows, ports, addresses, subnets, VLANs, areas) |
| **Context** | check what the drawing declares: VLAN table, networks in notes, colour keys |
| **Rules** | change settings, see and manage your rules, see which rule decided what |

A sensible order for a first look: counters at the top (do the numbers of devices and links look right?) →
**Review** tab → spot checks in the **Drawing** by clicking a few devices and links.

## 5 Fixing what is wrong, in the page

There are four levels. Use the lowest one that solves the problem for all drawings at once.

### 5.1 Correct one shape

Click the shape, open **Selection**. In the form you can set:

| field | effect |
|---|---|
| role | what the shape is: `node` (device), `edge` (link), `container` (area), `label` (text), `ref` (bubble), `note`, `ignore` |
| kind / link type | `switch`, `router`, `firewall` … or your own word; for lines `fibre`, `tunnel`, `wireless` … |
| name | the device or area name |
| belongs to | for a text: the shape it describes (press *pick*, then click the shape in the drawing) |
| end a → / end b → | for a line: the device an end really leads to (*pick*) |
| network | the network for short addresses written here, e.g. `10.1.2.0/24` |
| more | extra properties, one per line: `latency_ms = 12.5`, `provider = ACME`; numbers and true / false are stored as such |
| the remarks … are fine | the remarks on this shape are not listed again |

*Save & re-run* converts everything again; *Remove correction* returns the shape to the rules.

### 5.2 Make it a rule

One correction rarely stands alone: if one "Acme X200" icon is a switch, all of them are. Under the form, open
**Make it a rule**:

1. *all shapes that* … choose what makes the shape typical. The list is built from the shape you selected:
   its stencil, a stencil name containing a word, its fill colour, its outline (plain rectangle / circle), a
   text pattern (prefilled from the name, e.g. `^sw[-_ ]?\d`), its layer; for lines the line colour, the dash
   pattern or a text pattern.
2. *in* … all drawings, this file only, or this page only.
3. *get the role* / *get the kind* … what they should become. For lines you can also set a property
   (`medium = fibre`).
4. **Show what it catches** counts the shapes the rule would hit on all pages and marks them in the drawing.
5. **Save rule & re-run**.

The rule is listed under **Rules › Your rules**, where you can click it to see what it decides, or delete it.
Your rules are asked before the built-in ones; among your own, the newest wins.

### 5.3 Change a setting

**Rules** tab, grouped by subject. Each change is saved and applied at once; *reset* returns to the default.

| group | typical reason to go there |
|---|---|
| Pages | skip title pages, legends, rack views, floor plans (*Skip the page shown now*) |
| Devices | the same name on several pages is / is not the same device |
| Addresses | an address plan on one page should not apply to the other pages |
| Bubbles | numbering runs across the whole file; three equal bubbles mean a star, not a mesh; `a` = `A` |
| Lines | many link ends stay open (raise the snap distance) or attach to the wrong neighbour (lower it) |
| Texts | captions stay unattached (raise the reach) or go to the wrong device (lower it) |
| Crypto gateways | your boxes have another number of red / black interfaces |

### 5.4 Switch a rule off, or write anything else

**Rules › Rules at work** lists every rule that decided something in your drawings, with the number of shapes.
Click a name to see those shapes. *switch off* disables a rule that gets your drawings wrong; the next rule in
line then decides.

**Rules › Advanced** shows the saved file as text. Anything the tool can be configured to do may be written
there (`visio2graph init-config all.yaml` writes every setting with its explanation). The text is checked before
it is saved; a mistake is reported and nothing changes.

### 5.5 Say what a colour means

If the selected text or line has a colour, **This text colour has a meaning** (for lines: *This line colour …*) lets you state it: a VLAN, a network, a
name. Short addresses written in that colour (or on lines of that colour) are then completed from that network.
Colours used in a coloured VLAN table or a legend are learned without this.

## 6 What each remark means and what to do

| remark | meaning | what to do |
|---|---|---|
| `unknown-type` | a device whose kind no rule could tell | set the kind, then *Make it a rule* for the stencil or the name pattern |
| `low-confidence` | a device or link found by position rather than by glue | check it; if right, *accept as it is* |
| `dangling-link` | one end of a line found no device | *end a / end b* → pick; many of them: Rules › Lines |
| `self-loop` | both ends found the same shape | pick the right device for one end |
| `ambiguous-label` | a text could belong to two things about equally | check *belongs to*, pick the other one if wrong |
| `orphan-text`, `stray-caption` | a text that belongs to nothing found | pick what it belongs to, or role `ignore`; many: Rules › Texts |
| `repeated-name` | one name labels several shapes or areas on a page ("Access switch", "Spoke network") | nothing, it is taken as a caption |
| `same-name` | equal names on different pages or in different files, but the drawings contradict each other (devices: serial number, addresses; areas: different networks); kept apart | nothing if they are different things; else Rules › Devices |
| `type-conflict` | one device is drawn with different icons | set the kind on one of the shapes |
| `duplicate-ip` | an address is shown by devices with different names, or of different kinds (a switch and a firewall); they are kept apart | check the drawing; files of unrelated networks: Rules › Devices › *within one file* |
| `unresolved-ip` | a short address (`.254`) and no network for it | enter the *network* on the shape or the link |
| `ambiguous-address` | a short address fits several declared networks | enter the *network*, or state a colour key |
| `address-plan-other-page` | short addresses were completed from a plan on another page | fine if the pages belong together; else Rules › Addresses |
| `ambiguous-reference` | a bubble sits equally close to two devices; the first was taken | check the link, set its *end a* |
| `maybe-step-numbers` | circles 1, 2, 3 … were read as bubbles but may number the steps of an explanation | switch off the rule `bubble` under Rules › Rules at work, or role `ignore` |
| `unmatched-reference` | a bubble without a partner | check the content in the drawing (case matters), or role `label` |
| `reference-group` | three or more equal bubbles | Rules › Bubbles decides how they are joined |
| `crypto-sides` | red / black of a gateway link could not be told, or too many links on a side | write `red` / `black` at the link end, colour the line, or extend the words (Advanced: `crypto.sides`) |
| `mixed-domain` | a device is wired to a red and a black interface without a gateway between | check the wiring; this is what the check is for |
| `domain-mismatch` | a device stands in an area named red / black but is wired to the other side | check the cable or the name of the area |
| `unnamed-device` | a device without a name (only if `review.flag_unnamed` is on) | enter a *name* |
| `link-data-unmatched` | a row of a `--link-data` file names two devices that have no link | check the names in the CSV |

The Review tab has a filter by kind: work through one kind at a time. Fixing the cause of a frequent remark with a
rule or a setting usually removes dozens at once.

## 7 Where your changes live

Two files in the output folder, both plain text:

- **`overrides.json`** – corrections of single shapes, addressed as `file#page#shape`. They only make sense for
  the drawings they were made for.
- **`review_config.yaml`** – settings and rules. This is an ordinary config file and independent of any drawing.

`convert` and `review` read both from the output folder you name with `-o`, so a later run gives the corrected
result without further options. `--no-saved-rules` ignores the saved config for one run.

To use what you built for **other drawings**, pass the file like any config:

    cp out/review_config.yaml house_style.yaml
    visio2graph convert other_diagrams/ -o out2 -c house_style.yaml

Keep `house_style.yaml` with your documentation; it is the description of how your organisation draws.

## 8 Several pages, several networks, many files

All pages of all files given in one run end up in one graph. What that means, and the switches:

**The same device on several pages or in several files** becomes one device when the name is the same (an overview
page and a detail page, the firewall that appears in every site drawing). Names that are too generic to identify
anything (`Switch`, `PC`, `Server 1`) are never used for this.

**Different devices with the same name** (every site page has its own `SW1`) are kept apart when the pages
contradict each other: another serial number, loopback or management address, the same port with two addresses, or
simply another address under the name. This is reported as `same-name`. If your pages carry no such details and
still show different networks, set *Rules › Devices › The same name means the same device* to *within one file*
or *never*.

**Files of unrelated networks in one run** (several customers, a collection of examples): set it to *within one file*
from the start. Otherwise two firewalls that both happen to be called `FW-EDGE` become one. A shared address alone
never joins devices of different kinds.

**Areas** (`DMZ`, `Site A`, a subnet box) follow the same setting. With the default, an area of the same name on
another page or in another file is the same area, unless the networks written on the two do not overlap. A name written
on several separate boxes of *one* page ("Spoke network" left and right of the hub) is a caption: the areas stay
separate (`repeated-name`). Names that say what the area is (`DMZ`, `OSPF Area 0`, a VLAN, a subnet) always mean the
same one.

**Pages that are not network diagrams** (cover, legend, rack view, floor plan): *Rules › Pages › Skip the page
shown now*, or a pattern on page names.

**An address plan, VLAN table or colour key on one page** is also used for the other pages of the same file,
never for other files. Addresses completed that way are marked (`derived_by: document`) and reported once per
page. If your pages show unrelated networks: *Rules › Addresses › … apply to their own page only*.

**Bubbles** pair up within their page first, because numbering usually restarts on each page; a bubble that is
alone on its page looks for its partner among the lone bubbles of the other pages.

**Rules for one file or page only**: *Make it a rule* has an *in* field for that.

**Two files with the same name** in different folders are told apart by their path.

**Background pages** (title blocks shared by pages) are converted separately by default; *Rules › Pages* can skip
them.

## 9 Bubbles, crypto gateways, short addresses

**Bubbles.** A small circle (or an on-/off-page reference shape) with a short code beside a device stands for a
link that is not drawn; the other bubble with the same content is the other end. They need no line to the device.
Check in the *Data › Links* table: recovered links carry `bubble <content>` in the details. A port or address
written right next to a bubble goes to that end of the link. If your bubbles are not circles, select one and
*Make it a rule* with role `ref`.

**Crypto gateways.** Devices named or drawn as `SINA …`, `Kryptobox`, `Encryptor` and similar get the kind
`crypto_gateway`. For each of their links the side is taken from a word at the link end (`rot`, `schwarz`, `red`,
`black`), the line colour, what is at the other end, or by elimination. In the Graph view red links and devices
are drawn red, black ones dark; a dashed ring marks gateways and devices that touch both sides. Area names such as
`INSIDE` or `OUTSIDE` count as red or black only in files that contain a crypto gateway. If your gateways
are not recognised, set the kind on one and make it a rule; if they have other port counts, *Rules › Crypto
gateways*.

**Short addresses.** `.254` is completed from, in this order: the VLAN on the same line or implied by the port,
the text colour, an area named like the role word, the subnet on the link, the line colour, the device's own
networks, the surrounding area boxes, notes on the page, notes in the file. *Selection* shows for every address
what it was completed from. Where nothing decides, the address is reported, not guessed.

## 10 Into Neo4j

    cypher-shell -u neo4j -p <password> -f out/neo4j/import.cypher
    # or, with the neo4j Python package installed (pip install .[neo4j]):
    visio2graph push out --uri bolt://localhost:7687 --password <password>

The import uses `MERGE` on stable ids: running it again after a re-conversion updates the graph instead of
duplicating it. Devices that disappeared from the drawings are not deleted by the import.

Things to try in the Neo4j Browser:

    MATCH (d:Device)-[l:CONNECTED_TO]-(e:Device) RETURN d.name, l.a_interface, l.b_interface, e.name LIMIT 50
    MATCH (d:Device) WHERE d.type = 'unknown' RETURN d.display, d.pages
    MATCH (d:Device)-[:HAS_INTERFACE]->(p)-[:HAS_IP]->(i) WHERE i.vlan = 20 RETURN d.name, p.name, i.address
    MATCH (a)-[l:CONNECTED_TO]->(b) WHERE l.via_reference IS NOT NULL RETURN a.name, b.name, l.via_reference
    MATCH (d:Device {security_domain: 'red'})-[:CONNECTED_TO]-(x:Device {security_domain: 'black'}) RETURN d.name, x.name

Values are typed (VLAN ids and speeds are numbers, lists are lists, addresses have an integer form for range
queries); the README lists the whole model. Every device keeps its position in the drawing (`x`, `y`, `page`).

To add measured values such as latency to links: `--link-data file.csv` with columns `a`, `b` (device names) and any
further columns, or the *more* field of a link in the review page.

## 11 Working through a large stock of drawings

1. **Pilot.** Take three to five drawings that differ in style. `review` them, fix by rule and setting until the
   Review tab holds only real questions. This is where almost all the work is.
2. **Freeze the style.** Copy `out/review_config.yaml` to `house_style.yaml`.
3. **Run everything.** `visio2graph convert all_diagrams/ -o all -c house_style.yaml`. One unreadable file does
   not stop the run; it is listed.
4. **Triage by numbers.** Open `all/review.csv` in a spreadsheet and count by kind of remark and by file. A file
   with many remarks is drawn differently: open it in `review` with the same `-o all` and add what is missing.
5. **Import.** When the remaining remarks are acceptable, import `all/neo4j/import.cypher`.
6. **Later changes** to drawings: run step 3 again and import again.

Drawings from different teams usually need two or three style files rather than one. Run each group with its own
`-c`, into its own output folder, and import them all: devices with the same name are joined in the database.

## 12 When something looks wrong

| what you see | likely cause | what to do |
|---|---|---|
| far too few devices | devices are drawn as plain shapes without links, or sit on a hidden layer | tick *show ignored*, click one in the Drawing: Selection says which rule decided; set role `node` and make it a rule |
| far too many devices | decorative icons, legend symbols, rack parts became devices | select one, role `ignore`, make it a rule for the stencil; or skip the page |
| devices exist but have no name | names are loose captions that were not attached | Rules › Texts (reach); check a caption's *belongs to* |
| captions attached to the wrong device | captions sit systematically on one side | usually learned per page; else lower the reach under Rules › Texts |
| links missing | lines end short of the symbols | Rules › Lines: raise the snap distance |
| links to the wrong device | symbols stand very close | Rules › Lines: lower the snap distance; fix single ones with *end a / end b* |
| a thick line with many devices became a `Segment` | a shared line / bus | intended; with exactly one switch on it, the devices are attached to that switch |
| one device where there should be several | equal names on different pages | Rules › Devices |
| several devices where there should be one | names differ slightly (`sw1` / `SW1.corp.local` are joined, `sw-1` / `sw1` are not) | set the *name* on one of them |
| ports end up on the wrong link end | labels sit near the middle of short lines | fix single ones via *belongs to* (`<line key>:a` or `:b`) |
| addresses missing | written as pictures, or in a format the patterns do not cover | *more* on the device; new patterns: Advanced (`extractors`) |
| everything is `unknown` | own stencils with product names | *Make it a rule* per stencil or per naming habit; ten rules usually cover a stencil set |
| the browser cannot open the page | `review` is not running (any more), or runs on another computer | look at the terminal; the address must be the one it printed; see section 2 for another port or a tunnel |
| "This page is out of date. Reload it." | the review server was restarted | reload the browser page |
| a `.vsd` file is rejected | no converter found | install LibreOffice, or save the file as `.vsdx` in Visio |
| the page is slow | several thousand shapes on one page | use the search box and *this page* in the Graph view; the conversion itself is not affected |

To see why a shape was read the way it was: click it. *decided by* names the rule; *Rules › Rules at work* shows
everything that rule decided.

If a drawing makes the tool fail outright, that is a bug in the tool. `python3 tests/fuzz.py 300 1 your.vsdx`
damages copies of your file at random and reports any crash; `python3 -m pytest tests -q` runs the test suite.

## 13 What the tool does not do

- It reads the Visio file, not a picture of it: text inside pasted images and meaning that exists only visually
  (a legend made of icons without words) is not understood.
- It does not invent: an address that fits several networks, a bubble without a partner, a gateway link whose side
  nothing tells are reported for you to decide.
- The review page keeps texts apart where there is room. Symbols that lie on top of each other in Visio also do so in
  the page, with their names; the *force-based* layout separates them.
- Bubbles are matched by their content alone. Reusing the same content for unrelated links on one page joins them.
- Red / black domains follow the drawn cables; separation by VLAN on a shared switch is not modelled.
- Free text ("will be replaced in Q3") is kept as description, not interpreted.
- The examples and tests are built from published designs and from descriptions of how such diagrams are drawn; a
  new house style will need a few rules of its own. That is what sections 5 and 11 are for.
