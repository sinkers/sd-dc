---
title: Let the agent design, and let the checks decide
date: 2026-12-29
description: Why every tool in SD-DC returns a pass, a fail or a refusal with a reason, and what that looks like for a pipe, a cable and a site layout.
image: img/pipe_demo.png
image_alt: The piping tool review sheet: four DN150 chilled-water pipes routed from two chillers to two CDUs, in plan view.
og_crop: 20,240,762,400
tags: agents, mcp, data-centre-design
---


Ask a language model which cable a 400 kW feeder needs and you will get a fluent answer. It will name a size,
mention derating, perhaps quote a table. Some of the time it will be wrong, and nothing in the answer tells you
which time. In most software that is an annoyance. In a data centre it is a cable that runs hot, a pipe that can't
be installed, or a hall that is short of cooling on the hottest hour of the year.

SD-DC is an open set of data centre design tools built around one rule: **the agent proposes, a deterministic
check decides.** The agent chooses which tool to call, in what order, and explains the result to a person. It
doesn't do the engineering arithmetic. Each tool answers one question, and the answer passes or fails against
something that isn't a language model: a standard, a geometry rule, an energy balance.

Here is what that looks like in three tools in the repository. Everything below runs on synthetic examples that
ship with the code.

### A pipe that can't be built says why

![Four DN150 chilled-water pipes routed from two chillers to two CDUs, shown in plan, two elevations and an
isometric. 4/4 routed.](../../img/pipe_demo.png)

*The piping tool's review sheet for an invented plant room: four DN150 pipes from two chillers to two CDUs, supply
blue and return red, elbows to scale. Anything that broke a rule would be drawn red.*

The piping tool routes orthogonal pipes from nozzle to nozzle around obstacles, with straights long enough for
real elbows. A route that succeeds comes back as corner points, straights and elbows, lengths, a bill of materials,
the validator's verdict, a hash of the request, and a connection ready to write into the shared site model.

The interesting case is the route that can't be built. The tool doesn't draw something close and hope. It
refuses, and says why:

```json
{"status": "failed", "reason": "blocked_nozzle",
 "nozzle": "CH2.in", "obstacle": "R-1/run2",
 "suggest": ["move R-1/run2 at least 218 mm further from CH2.in",
             "use DN40, which needs 147 mm"]}
```

An agent can act on "move it 218 mm" or "drop to DN40". It can't act on a plausible drawing with a clash buried in
it. There are five refusal reasons, from a blocked nozzle to no path within the length budget, and two of the
router's test scenarios exist to be refused. A correct refusal is a passing test.

### A cable size is right or wrong against the standard

The cable-sizing tool picks the smallest conductor, with parallel runs, neutral and earth, that passes current
capacity, voltage drop, short circuit and earth fault loop impedance to AS/NZS 3008.1.1 and AS/NZS 3000, with every
factor shown. It is verified against the standard's own worked examples.

Two details matter for agents. First, the browser tool, the REST API and the MCP server all call the same service
layer, so a person and an agent can't get different answers to the same question. Second, if an agent asks for a
size under a standard whose rating table isn't loaded, it gets a tool error naming the table it needs, not a
number that looks right.

The service engine's test file is 158 checks that run in under a second. That makes it a reward signal as much as
a test suite: an agent changing the design can run it after every step.

### A layout either passes every rule or it doesn't

![Yard plant placed around a data hall on the synthetic 50 MW example, with the worst pair of each clearance rule
dimensioned.](../../img/placement_search.png)

*site-placement on the synthetic 50 MW example: the best passing layout found by the search.*

Site placement puts the yard plant (transformers, power skids, generators, chillers) around a building and tests
the layout against a rule list: boundary, overlaps, clearances, crane lifts, tray routes. On the 50 MW example that
is 124 pieces of plant, 172 links generated from an ontology of what connects to what, and 14 rules.

The search tried 796 layouts. 525 passed every rule. Of those, the best needs 85.1 tonnes of conductor, against
274.7 tonnes for the same plant in plain rows. The costs in the example are at invented rates and only rank layouts
against each other, but the ranking is the point: once every candidate has a verdict, "cheapest layout that passes"
is a search, not an argument.

### Why build it this way

Data centre design suits agents for a plain reason: almost every answer is checkable. A cable passes the standard
or it doesn't. A pipe route closes or it doesn't. A layout meets the clearances or it doesn't. That turns the work
into a loop an agent can run: propose, check, read the reason, change the design, check again.

The repository has about 950 tests and checks today, about 620 of which run without the licensed standards tables.
`./run-tests.sh` runs them all.

### What isn't there yet

Two tools speak MCP (cable sizing with five tools, piping with six). Most of the rest are command-line tools that
take their own JSON rather than the shared site model. There is no orchestrator that takes a brief and returns a
design package, no layout engine for a whole hall, and no costing beyond site placement's ranking. Every result is
a draft for an engineer to check, and the audit trail exists so a person can disagree with it.

### Try it

```
git clone https://github.com/sinkers/sd-dc
cd sd-dc
./run-tests.sh
claude mcp add cable-sizing -- python3 cable-sizing/mcp_server.py
claude mcp add piping -- python3 piping/mcp_server.py
python3 site-placement/placement.py evaluate site-placement/example/project.json --plot
```

The code is on GitHub at [sinkers/sd-dc](https://github.com/sinkers/sd-dc) under the MIT licence. Next week:
what an AI training run does to a data centre's grid connection, and which layer smooths it.

