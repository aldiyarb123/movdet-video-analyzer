
# Action Anticipation — Event Definitions

**Project:** MOVDET Video Analyzer
**Task:** DIP-47
**Status:** Proposed — pending team review
**Camera setup:** One stationary RGB camera
**Initial target objects:** Laptop, backpack, suitcase

## 1. Purpose

This document defines the events used by the Action Anticipation
component.

The system must distinguish between:

- Pickup — a person picks up an object.
- Handover — one person transfers an object to another person.
- No-event — no completed target action occurs.

The definitions are used by annotators, backend developers,
frontend developers and model evaluators.

## 2. Event Classes

### 2.1 Pickup

A Pickup is a completed action in which a participant takes an
object from its supporting surface or location and gains control
over it.

Examples:
- Picking up a laptop from a desk.
- Taking a backpack from a chair.
- Lifting a suitcase from the floor.

A Pickup is completed when:
1. The participant makes physical contact with the object.
2. The object becomes separated from its original supporting surface.
3. The participant demonstrates control over the object.

First contact and completion must be annotated separately.

### 2.2 Handover

A Handover is a completed transfer of an object from a giver
to a receiver.

Examples:
- One person gives a laptop to another person.
- A person passes a backpack to a colleague.
- A person hands a suitcase to another participant.

A Handover is completed when:
1. The giver makes contact with the object.
2. The receiver makes contact with the object.
3. The receiver gains control over the object.
4. The giver releases control.

Receiver contact alone does not mean that the Handover
is completed.

### 2.3 No-event

No-event means that no completed Pickup or Handover occurs
within the annotated observation interval.

Examples:
- A person reaches towards a laptop but does not touch it.
- A person touches a backpack but does not pick it up.
- A person adjusts an object without lifting it.
- A person offers an object but the receiver does not accept it.
- Two people shake hands.
- A person walks past a suitcase.

No-event examples are important for measuring false alerts.

## 3. Event Timing

All timestamps are measured in seconds relative to the
beginning of the original source video.

### 3.1 First Contact

The contact_time is the earliest visible moment when
the initiating participant physically touches the target object.

For Pickup, this is the first contact by the person picking
up the object.

For Handover, this is the first contact by the giver.
It records the giver's initial interaction with the object and
is not the target timestamp for Handover anticipation.

### 3.2 Receiver Contact

The receiver_contact_time is the earliest visible moment when
the intended receiver physically touches the object during
a Handover.

This field is not applicable to Pickup.

### 3.3 Completion Time

The completion_time is the moment when the target action
meets its completion criteria.

For Pickup, the object is lifted from its original support
and controlled by the participant.

For Handover, the receiver has gained control and the giver
has released the object.

Completion must not be confused with first contact.

## 4. Cancelled Actions

An action is cancelled when an initiating participant starts
an interaction but does not complete the target event.

Examples:
- A person reaches for a laptop and withdraws their hand.
- A person touches a backpack but leaves it in place.
- A giver offers a suitcase but takes it back before the
  receiver gains control.

Cancelled actions are labelled as No-event with the outcome
"cancelled".

They must not be labelled as completed Pickup or Handover.

## 5. Occlusion

Occlusion occurs when a participant or target object is
partially or completely hidden from the camera.

Rules:
- If the event can still be identified reliably, annotate it.
- If the contact or completion moment cannot be determined,
  mark the relevant timing as unknown.
- If the event outcome cannot be established, use the
  ambiguous annotation status.
- Do not invent timestamps for invisible actions.

Occlusion must be recorded in the visibility field.

## 6. Ambiguous Cases

An annotation is ambiguous when the available video evidence
does not allow a reliable decision.

Examples:
- The object disappears behind a participant.
- Two participants interact with the same object and their
  roles cannot be distinguished.
- The object is partially outside the camera frame.
- It is impossible to determine whether the object was
  actually lifted or only moved.

Ambiguous examples must be flagged for team review.

They must not be silently converted into confirmed positive
or negative examples.

## 7. Event Timing and Forecast Horizons

The primary anticipation horizon is 1.0 second.

Additional evaluation horizons are:
- 0.5 seconds.
- 2.0 seconds.

Forecasts target the beginning of the event, represented by
the first contact time.

For Pickup, the target time is the first contact by the
person initiating the pickup.

For Handover, the target time is the receiver_contact_time:
the earliest visible moment when the intended receiver
physically touches the transferred object. The giver's initial
contact is not the target timestamp.

The model must issue its forecast before this target time
to count as anticipation.

## 8. Annotation Requirements

Each annotation must identify:

- source_video_id
- session_id
- participant_ids
- object_id
- action
- contact_time
- completion_time
- visibility

For Handover, receiver_contact_time is required. It is not applicable to Pickup.

Additional fields may include:
- outcome
- annotation_status
- notes

All timestamps must refer to the original source video,
not to an extracted video window.

## 9. Initial Object Categories

The first supported target objects are:

| Object | Description |
|---|---|
| laptop | Portable computer |
| backpack | Backpack or rucksack |
| suitcase | Travel suitcase |

Other objects are outside the initial scope unless
the team explicitly approves an extension.

## 10. Annotation Review

All team members must review representative examples of:

- Completed Pickup.
- Completed Handover.
- No-event.
- Cancelled actions.
- Occluded events.
- Ambiguous cases.

Disagreements must be documented and resolved before
the annotation protocol is treated as final.

## 11. Open Decisions

The following decisions require team agreement:

1. The exact minimum evidence required to establish object
   control after lifting.
2. How to handle events that begin before the recording starts.
3. Whether ambiguous examples are excluded from training
   or retained with a separate status.
4. The visibility levels and their exact allowed values.
5. How to handle overlapping Pickup and Handover events.

## 12. Definition of Done

- Event classes are defined.
- First contact, receiver contact and completion are distinct.
- Cancelled, occluded and ambiguous cases are documented.
- Forecast target timing is defined.
- All three team members review representative examples.
- The document is linked to the relevant YouTrack issue.
