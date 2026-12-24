# The problem we are testing

**Working problem statement:** a small-site owner or security operator who has
video but no precise event time spends time scanning footage to reconstruct a
person–object interaction: which visible person picked up or received which
object, and when. MotionScope aims to bring the relevant footage and evidence
into one review flow. This is a problem hypothesis; interviews and timed tasks
have not yet established demand, savings or reliability.

The first setting is one stationary camera in a small office, classroom,
reception or equipment area, with a laptop, backpack or suitcase visible. Choose
one setting after interviews rather than claiming support for all of them.

## Three concrete tasks

| Operator's question | Desired answer | Evidence that must remain visible |
|---|---|---|
| “When was this backpack picked up?” | A candidate time and the relevant clip | Original video time, object track, visible person track and review status |
| “Was this laptop passed to another person?” | A candidate handover and its participants | Receiver contact and transfer completion are distinct; original frames are reviewable |
| “Can I review the relevant interactions without replaying everything?” | A short, navigable list of candidates | All candidate times, false candidates, missed events and unsupported intervals are measurable |

“Who” initially means an anonymous visible track within a recording. Tracking
does not establish a person's real identity or preserve identity reliably across
cameras or long occlusions. An operator confirms the visible action by reviewing
the footage. A candidate or forecast is not a confirmed event.

## Product value and research question are separate

The proposed product value is faster, more reliable review of recorded
interactions. The research question is whether a causal GRU can anticipate
pickup and handover from past observations better than simple baselines at the
same false-alert budget. An early forecast might help an operator pay attention;
it is useful only if its lead time survives processing and display latency.

A working anticipation model alone does not prove that video search is easier.
A usable search interface alone does not prove anticipation quality. Evaluate
both. If users need retrospective review but derive no value from advance
alerts, keep that finding and reconsider the alert feature's priority.

## Boundaries of the first experiment

- One stationary RGB camera; laptop, backpack and suitcase; pickup and handover.
- Pickup's target time is first contact during a subsequently completed pickup.
  Handover's target time is the receiver's first contact during a completed
  transfer. Completion is recorded separately.
- Reaching, touching, adjusting an object and an incomplete offer are important
  negative examples. Occluded or ambiguous evidence stays marked as uncertain.
- No inference about intention, permission, ownership, wrongdoing or theft.
  A handover does not establish authorization; a pickup does not establish loss.
- No facial recognition, real-person identification, cross-camera identity,
  automatic intervention or guaranteed prevention.
- No claim of a verified business need, independently measured action accuracy,
  or a world-first invention. Existing detector, tracking and training code is
  engineering progress, not evidence of those claims.

Use the precise definitions in [event-definitions.md](../action-anticipation/event-definitions.md)
and [annotation-protocol.md](../action-anticipation/annotation-protocol.md).

## Validate the need before a larger collection campaign

**Owner:** Aldiyar coordinates; all three members participate. A suggested first
round is 3–5 people who currently review footage in the chosen setting. This is a
small discovery round, not a representative market study. Record the actual
sample and limitations. Do not invent interviews to fill a report.

First round (DIP-78): an anonymous written questionnaire on 23 December 2026 with three
counted respondents, not an oral interview. Results, limits and proposed changes are in
[dip-78-interviews-sus.md](../action-anticipation/dip-78-interviews-sus.md). The values in
the threshold table below stay pending.

Ask about a recent real task before showing the proposed model:

1. What happened the last time you had to find a person–object interaction?
2. What did you know at the start: object, time range, camera or person?
3. How did you search, how long did it take, and where did you lose time?
4. What evidence was needed to answer the question confidently?
5. What do you already use: timestamps, motion search, bookmarks or an NVR tool?
6. What mistakes matter: a missed interaction, an irrelevant candidate, or a
   wrong participant association? How do you discover and correct them?
7. How many irrelevant candidates could you review per hour or per shift?
8. Would an alert roughly one second ahead change any decision? Ask for a
   concrete action and the time it needs. “Interesting” is weaker than a usable
   action; no possible action is a valid result.
9. Which capture and privacy constraints would prevent a pilot?

Keep anonymized notes, the participant role, date, setting, current method,
measured or self-reported task duration, exact supporting examples, contrary
evidence and the next decision. Distinguish observations from interpretations.
Keep names and identifiable recordings in approved private storage.

## Measure value with a comparison task

After a usable review flow exists, compare the current manual/NVR method with
MotionScope on recordings with independently reviewed ground truth. Include
positive events, hard negatives and footage containing no relevant event.
Ask the participant to find a specified interaction and identify its time and
anonymous participant/object tracks. Use comparable, different recordings and
counterbalance tool order so memory and practice do not produce the apparent
improvement. Report footage length, task difficulty and participant count.

| Measure | Definition | Comparison or decision |
|---|---|---|
| Review task time | Time from receiving the search question to a correct, evidence-backed answer; record unsuccessful tasks too | Median and individual paired results versus the existing method |
| Missed events | Relevant confirmed interactions the operator or system failed to surface | Count and denominator, by action and visibility; distinguish operator and model misses |
| Wrong reconstruction | Incorrect person/object association, event class or timestamp outside the agreed tolerance | Error count and examples, not merely completion speed |
| Candidate review burden | Irrelevant candidates reviewed per footage hour and task | Include scrolling/replay time; compare with manual/NVR review |
| False alerts/hour | Unmatched alert groups divided by reviewed normal-footage hours | Use one fixed event matching and deduplication rule for all models |
| Useful lead time | (Target source-video time minus observation source-video time) minus measured end-to-end capture/processing/display latency | Report distribution and share above the user's required time; keep video and effective lead time separate |

If the target and delivered alert already use comparable wall-clock timestamps,
use target wall time minus alert-delivery wall time without subtracting latency
again. Do not mix media time with UTC or assume clock alignment was measured.
A configured prediction horizon is not measured lead time.

For anticipation, compare the GRU with `distance_velocity` and
`logistic_regression` on the same features, splits, event definitions and
false-alert budget. The primary experimental horizon is 1 second; 0.5 and
2 seconds are separate experiments. A horizon is a configured task, not a
promise that forecasts arrive that early.

The cache/evaluation excludes windows inside an already started action. Report
this limitation; its metrics alone do not establish complete coverage of a
continuous production alert stream. The known public bus-pan diagnostic is
neither a pickup/handover dataset nor a user validation task.

## Agree on thresholds before interpreting results

Fill this table after interviews and a pilot. These are decision fields, not
current achievements. Do not replace missing values with attractive targets.

| Decision | Value to agree | Evidence required |
|---|---|---|
| Primary setting and operator | Pending | Interview notes and an actual review workflow |
| Minimum worthwhile review-time reduction | Pending seconds or percent | Current task duration and participant feedback |
| Maximum acceptable event miss rate | Pending, with minimum event count | Consequence of misses and reviewed event ground truth |
| Acceptable false-alert budget | Pending alerts/hour and shift burden | Normal-footage duration and operator capacity |
| Required effective lead time | Pending seconds, or “no actionable early-alert need” | Concrete operator action and measured latency |
| Timestamp/reconstruction tolerance | Pending seconds and association rules | Review task definition and annotation agreement |
| Pilot go/change/stop decision | Pending | Full comparison including failures and uncertainty |

There may already be an experimental false-alert budget in a training
configuration. Record it as a configured development value; it becomes a
user-grounded requirement only after validation. Freeze the chosen operating
point on validation before an independent held-out test. Never tune on the test
set to satisfy a target retrospectively.

Suggested decision rules: proceed if a repeated, costly review task exists and
the pilot improves it without unacceptable misses or review burden; narrow the
scope if only one event or condition works; reconsider the premise if operators
already solve the task adequately or cannot act on short forecasts. Document
the evidence for whichever decision the team makes.
