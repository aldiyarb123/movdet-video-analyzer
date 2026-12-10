
# Action Anticipation — Annotation Protocol

**Project:** MOVDET Video Analyzer
**Task:** DIP-47
**Status:** Proposed — pending team review
**Primary camera:** One stationary RGB camera
**Initial objects:** Laptop, backpack, suitcase

## 1. Purpose

This document defines the procedure for annotating videos
containing Pickup, Handover and No-event activities.

The purpose is to ensure that all annotators follow the same
rules and produce consistent annotations.

All annotations must follow the definitions in
`event-definitions.md`.

## 2. Annotation Unit

The primary annotation unit is an original video recording.

Each recording must have:

- A unique source_video_id.
- A unique session_id.
- Participant identifiers.
- Original video timestamps.
- A record of object visibility.
- One or more event annotations, if applicable.

Annotations must refer to the original video timeline.

Extracted windows must not replace original video timestamps.

## 3. Required Metadata

Before annotating a recording, record:

| Field | Description |
|---|---|
| source_video_id | Unique original recording ID |
| session_id | Recording session ID |
| participant_ids | IDs of all relevant participants |
| object_id | ID of the target object |
| action | pickup, handover or no_event |
| contact_time | First contact time; null for No-event |
| receiver_contact_time | First receiver contact; required for Handover, null when not applicable |
| completion_time | Event completion time; null for No-event |
| visibility | Visibility condition |
| giver_id | Giver participant ID; required for Handover |
| receiver_id | Receiver participant ID; required for Handover |

Additional metadata:

- Video duration.
- Frame rate.
- Resolution.
- Camera identifier.
- Recording conditions.
- Annotator identifier.

All timestamps must be expressed in seconds from the
beginning of the original recording.

## 4. Annotation Procedure

Annotators must follow these steps.

### Step 1 — Inspect the recording

Watch the complete recording before annotating.

Identify:
- Visible participants.
- Target objects.
- Camera position.
- Lighting conditions.
- Occlusions.
- Potential Pickup and Handover activities.

Do not assign an event based only on a short isolated frame.

### Step 2 — Identify the event

Determine whether the recording contains:

- A completed Pickup.
- A completed Handover.
- A No-event example.
- An ambiguous event.

Use the definitions from `event-definitions.md`.

### Step 3 — Identify participants

Assign a stable participant ID to each visible person.

Examples:
- person_01
- person_02
- person_03

For Handover, distinguish:
- Giver: record their participant ID in `giver_id`.
- Receiver: record their participant ID in `receiver_id`.

Both fields are required for Handover annotations.

The same person must retain the same ID throughout
the recording.

### Step 4 — Identify the object

Assign an object ID to each target object.

Examples:
- laptop_01
- backpack_01
- suitcase_01

Object IDs must remain consistent throughout the recording.

### Step 5 — Mark event timestamps

Record the relevant timestamps.

For Pickup:
- contact_time: first physical contact.
- completion_time: object is lifted and controlled.

For Handover:
- contact_time: first contact by the giver.
- receiver_contact_time: first contact by the receiver.
- completion_time: receiver gains control and giver releases it.

For Handover anticipation evaluation, receiver_contact_time
is the target timestamp. The giver's contact_time is recorded
for annotation purposes but is not used as the forecast target.

For No-event:
- Set contact_time to null.
- Set receiver_contact_time to null.
- Set completion_time to null.
- Do not invent timestamps for actions that did not occur.
- Record the reason for the negative example.

### Step 6 — Record visibility

Use the following proposed visibility values:

| Value | Meaning |
|---|---|
| clear | Relevant participants and object are visible |
| partial_occlusion | Part of the object or participant is hidden |
| full_occlusion | Relevant object or participant is completely hidden |
| out_of_frame | Relevant object or participant leaves the camera frame |
| unknown | Visibility cannot be reliably established |

Visibility must describe the evidence available for
the annotated event.

### Step 7 — Record the outcome

Use the following proposed outcome values:

| Outcome | Meaning |
|---|---|
| completed | Target event was completed |
| cancelled | Action was initiated but not completed |
| no_event | No target action occurred |
| ambiguous | Event outcome cannot be established |

Ambiguous examples must be flagged for review.

## 5. Negative Example Collection

Negative examples are necessary to evaluate false alerts.

Annotators must include:

### 5.1 Reaching without Pickup

- A person reaches towards an object.
- The person touches the object.
- The person adjusts the object without lifting it.

### 5.2 Attempted Handover

- A person extends an object towards another person.
- The receiver does not accept the object.
- The giver takes the object back.

### 5.3 Similar Human Activities

- Handshakes.
- Passing close to another person.
- Walking near a target object.
- Gesturing towards an object.

These examples must not be labelled as completed Pickup
or Handover.

## 6. Recording Coverage

The dataset should cover different recording conditions.

The following dimensions must be considered:

| Dimension | Coverage |
|---|---|
| Participants | Different people |
| Objects | Laptop, backpack, suitcase |
| Lighting | Bright, normal, low-light |
| Camera angle | Different fixed camera viewpoints |
| Action speed | Slow, normal, fast |
| Object location | Desk, chair, floor |
| Visibility | Clear and partially occluded |

The camera must remain stationary during each recording.

Coverage gaps must be documented.

## 7. Independent Annotation Review

A subset of recordings must be independently annotated
by at least two team members.

The reviewers must compare:

- Event class.
- Participant IDs.
- Object IDs.
- Contact timestamps.
- Completion timestamps.
- Visibility.
- Event outcome.

Disagreements must be recorded and discussed.

The team must agree on corrections before using disputed
examples as confirmed ground-truth annotations.

## 8. Dataset Splitting Rules

Original recordings must be divided into training,
validation and test sets before generating video windows.

Splitting must respect:

- Participant IDs.
- Session IDs.
- Original source recordings.

The same participant or recording must not leak between
different dataset splits where this would compromise
independent evaluation.

Overlapping windows from the same original recording
must remain in the same split.

Duplicate or near-duplicate recordings must not cross splits.

The final test set must remain excluded from model tuning.

## 9. Long Negative Recordings

Long recordings without target events must be retained
for false-alert evaluation.

These recordings must have:

- Source recording ID.
- Session ID.
- Duration.
- Participant information, where available.
- Visibility information.
- Confirmation that no target event occurred.

They must be evaluated separately for false alerts per hour.

## 10. Annotation Quality Control

Before accepting an annotation, verify:

- All required identifiers are present.
- Event class matches the event definition.
- Timestamps refer to the original recording.
- Contact occurs no later than completion.
- Participant roles are consistent.
- Object identity is consistent.
- Visibility is recorded.
- Ambiguous cases are flagged.
- Negative examples have a documented reason.

Incorrect or incomplete annotations must be returned
for correction.

## 11. File Organization

Proposed annotation storage:

```text
dataset/
├── manifest.csv
├── annotations/
│   ├── video_001.json
│   ├── video_002.json
│   └── video_003.json
├── splits/
│   ├── train.txt
│   ├── validation.txt
│   └── test.txt
└── statistics/
    └── dataset_report.json
```

Raw videos must be stored outside Git.

The manifest must reference original video IDs and
their corresponding metadata.

## 12. Annotation Review Checklist

Before accepting a recording:

- [ ] Original recording has a unique ID.
- [ ] Session ID is assigned.
- [ ] Participants are identified and participant IDs are consistent.
- [ ] For Handover, giver_id and receiver_id are recorded correctly.
- [ ] Target objects are identified.
- [ ] Event class is assigned.
- [ ] Contact time is recorded where applicable.
- [ ] For Handover, receiver_contact_time is recorded.
- [ ] Completion time is recorded where applicable.
- [ ] For No-event, contact_time, receiver_contact_time and completion_time are null.
- [ ] Outcome is recorded.
- [ ] Annotation status is recorded.
- [ ] Visibility is recorded.
- [ ] Negative examples have a reason.
- [ ] Ambiguous cases are flagged.
- [ ] Independent review is completed where selected.

## 13. Open Decisions

The following points require team agreement:

1. Exact visibility categories and their final names.
2. Timestamp tolerance between independent annotators.
3. The percentage of recordings selected for independent review.
4. Final train, validation and test proportions.
5. The exact policy for recordings containing multiple events.
6. Whether uncertain examples are excluded from training.

## 14. Definition of Done

- Annotation procedure is documented.
- Positive and negative examples are covered.
- Recording coverage dimensions are defined.
- Independent review procedure is defined.
- Dataset splitting rules are documented.
- Long negative recordings are addressed.
- File organization is documented.
- All three team members review the protocol.
