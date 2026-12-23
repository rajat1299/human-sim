# human sim / context brief

23 december 2026 · proposed product and engineering decisions · read before implementation

## the decision this product should change

a designer is about to sign off on a kitchen. the drawing gives a shelf height. it does not say who can see an item on the shelf, whether they can touch it over the counter, or whether bringing it closer would help more than lowering it. give the designer an experiment they can inspect and repeat before changing the drawing.

the long-term product is a programmable way to test a physical design against varied human geometry and explicit tasks. the reusable unit is a task assertion against a versioned scene, body and movement policy. a kitchen is experiment 001. later the same core could evaluate a control panel, retail display or workstation. the previous kin projects explored faces and rendering. keep them intact. this project starts with gnm body and a new simulation core.

## the finished product

open an ifc kitchen, identify a cup and specify “retrieve this cup, fill it at the sink and bring it to the table.” the system resolves components, highlights uncertain hinges, dimensions and loads, and asks the designer to correct ambiguous facts. a standing person might step sideways to open a door. a wheelchair user might approach diagonally and need space for the footrests. opening the door changes the available space for every subsequent action. the engine must discover and test these strategies, including the return trip.

the result is a distribution of outcomes with replayable evidence. select a failing group, scrub to the first constraint, see the obstruction on the source element, inspect alternate attempts and edit the design. lowering the cabinet can improve grasp access while putting its open door in the path of another user. moving the cup forward can preserve the cabinet but sacrifice useful storage. the engine finds candidate changes, reruns the entire task, reports these tradeoffs and generates a reviewable design patch. a later drawing revision automatically reruns the same assertions.

ship one engine through a python library, command line, service, interactive 3d studio and design regression runner. support parametric and imported geometry, individual digital humans, calibrated populations, mobility aids, two-person encounters, articulated objects, time-dependent contact and effort, learned movement preferences, uncertainty, inverse design and empirical validation. the kitchen is the canonical integration test. a workstation and a shared circulation space test generality.

## three distinct questions

- **possible** asks whether any allowed strategy has a verified witness. one successful trajectory is enough. a failed optimizer rarely proves impossibility.
- **likely** asks how often people choose and complete each strategy. this requires observations, a fitted choice model and held-out validation. never use the number of successful solver restarts as a probability.
- **preferable** asks which design serves the specified users and objectives under uncertainty. keep reach, effort, time, cost and distributional losses visible so the designer controls the tradeoff.

## diagnostic example inside the full engine

1. open a cutaway of a counter and open wall cabinet. a dot represents a specified wrist position in empty space above the shelf. a separate mark represents a point to see. the person stands at a fixed distance.
2. pick a body that can see the mark but cannot place its wrist at the dot. display the line of sight, shoulder-to-target distance, arm length and exact shortfall. distinguish a geometric impossibility from an inconclusive search.
3. lower the shelf by 150 mm. the shelf, dot and mark move together. keep the person, stance, solver settings and camera fixed. overlay both poses or show the prior reach boundary. show the first changed constraint.
4. run the edit across the same saved bodies. click any changed cell to recover its evidence. show who lost visibility alongside who gained reach. include unchanged and unresolved cases.
5. compare lowering the shelf with bringing the target forward. prefer an edit only when it meets the declared constraints and improves the chosen outcome. export a report another engineer can replay.

another informative test is a pair of bodies of similar stature with different arm proportions. if they produce different outcomes on a shared layout, show the measured difference. if the sampled data contains no such pair, say so. use an explicitly constructed pair for a teaching example.

## why gnm matters

google's body preview separates changes in skeletal dimensions from changes in surface shape. use that separation for a controlled experiment. hold the skeleton fixed, vary body shape, and check whether a surface-dependent clearance changes while arm length stays fixed. then hold surface coefficients fixed and vary skeletal proportions. this can reveal when a height-only mannequin misses a design constraint. measure the incremental value before building a more expensive simulator.

the [body guide](https://github.com/google/GNM/blob/main/gnm/shape/README_BODY.md) describes v4 loading, skeletal sampling and pose inputs. the [model overview](https://google.github.io/GNM/body/) distinguishes 64 pose controls from 24 additional skinning joints and documents the missing trained pose correctives. see the [shape package](https://github.com/google/GNM/tree/main/gnm/shape) for backends and the [repository](https://github.com/google/GNM) for licensing. sources checked 23 december 2026. pin a tested revision and asset digest at implementation time.

gnm supplies geometry. we must supply scene semantics, stance, allowed motion, contact rules, visibility, search, evidence and validation. a rendered pose alone cannot establish task success. a distribution of model samples cannot establish population coverage.

## scope and wording

| question | diagnostic output | interpretation limit |
|---|---|---|
| can the wrist get there? | static endpoint witness or geometric bound | fixed shoulder, no stepping or leaning, no grasp or path |
| is the point visible? | segment from eye midpoint to mark and first blocker | ignores gaze limits, acuity and item recognition |
| what is in the way? | nearest declared proxy pair and signed clearance | only listed proxies and obstacles, no guarantee of skin clearance |
| how much did posture change? | elbow flexion and upper-arm elevation in degrees | descriptive angles only, no injury or comfort score |
| did an edit help? | paired transitions and counts over saved synthetic bodies | conditional on model, sample and task assumptions |

a green mark means a witness exists under the displayed checks. reserve red for a proved failure under those assumptions. amber means unresolved. gray means invalid input or execution error. label incomplete runs prominently. never describe synthetic fractions as a percentage of customers. no certification, accessibility compliance, safety or medical conclusions.

## full-system acceptance demonstration

run the same design through a fixed-stance test and a free-strategy test. for one person, show a fixed-stance failure resolved by stepping. for another, show a valid final pose with a blocked approach. demonstrate a moving-door conflict invisible to a closed-door test. include a seated route with the actual chair envelope, an object transfer, and two people negotiating a narrow aisle. create controlled fixtures to force each case, then show what actually happens on the imported project.

evaluate 1,000 saved synthetic identities on baseline and candidate kitchens. report the full terminal status matrix and compute cost. keep empirical evaluation separate. show a held-out physical trial with synchronized predicted and observed trajectories, explain a mismatch, and show the validity limits of each metric. produce an element-level change proposal with evidence, apply it to a copy, reimport it and reproduce the result. a second run must identify only changed dependencies.

## what would change our direction

if simple linked segments match gnm-derived outputs within measurement uncertainty, keep the simpler runtime and use gnm for offline generation and inspection. if stance changes dominate design changes, expose stance sensitivity before recommending edits. if real users consistently choose strategies the engine underweights, refit the strategy model and repeat validation on fresh holdouts. a faster renderer would not resolve those errors.

the kitchen and 1,000-body ambition come from the earlier exploration. the dimensions, tests, architecture, agent split and thresholds in this handoff are proposed defaults. there is no chosen reference population, validated joint-limit dataset or measured performance claim.
