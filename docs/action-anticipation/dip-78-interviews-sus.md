# DIP-78: operator questionnaire and repeated SUS

Issue: [DIP-78](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-78).
Owner: Asylkhan. Branch: `DIP-78-interviews-sus`. Related: DIP-62 (usability sessions
and SUS, [usability-test.md](usability-test.md)), DIP-75 (timed search,
[search-time-study.md](search-time-study.md)), need validation in
[problem-validation.md](../orchestration/problem-validation.md).

**Summary.** Three people who work with CCTV answered a short anonymous questionnaire.
All three search recordings by watching or speeding them up. Two need more than an hour to
find one moment, and all three have missed something. They rated automatic pickup/handover
moments as useful (5, 4, 5). Trust is mixed: one respondent would use the system as an
approximate guide, one trusts AI in general, and one gave a "Yes" that can be read both
ways. This is a pilot with three respondents. It indicates a need worth testing and does
not establish requirements.

## 1. Method

- **Form**: an anonymous Google Form with 13 questions, 23 December 2026.
- **Consent**: question 13 was mandatory, and every received response answered "Yes".
- **Kind of study**: a **written questionnaire with open questions**, **not** an oral
  interview. There were no follow-up questions, so answers could not be clarified. The
  respondents described typical situations, not one recent real task in detail as the
  interview guide in [problem-validation.md](../orchestration/problem-validation.md#validate-the-need-before-a-larger-collection-campaign)
  suggests.
- **Data handling**: no names or contact details were collected. Respondents are
  identified here only as R1–R4 in order of receipt. The raw form export is not committed.

### Questions (original Russian, English translated)

| # | Question (original) | Question (translated) | Answer type |
|---|---|---|---|
| 1 | Кем вы работаете? | What is your job? | Security / Salesperson or cashier / Storekeeper / Administrator / Other |
| 2 | Где вы работаете? | Where do you work? | Shopping mall / Shop / Warehouse / Office / Other |
| 3 | Как давно вы работаете с камерами видеонаблюдения? | How long have you worked with CCTV cameras? | Less than a year / 1–3 years / More than 3 years |
| 4 | Сколько камер обычно у вас на контроле? | How many cameras do you usually monitor? | 1–5 / 6–20 / More than 20 |
| 5 | Когда вам приходится пересматривать записи? Опишите типичную ситуацию. | When do you have to review recordings? Describe a typical situation. | Free text |
| 6 | Как вы сейчас ищете нужный момент на записи: перематываете, ускоряете, используете поиск? | How do you currently find the moment you need in a recording: rewind, speed up, use search? | Free text |
| 7 | Сколько обычно уходит времени, чтобы найти один нужный момент? | How long does it usually take to find one moment you need? | Up to 5 min / 5–15 min / 15–60 min / More than an hour |
| 8 | Что больше всего мешает или раздражает при поиске на записях? | What hinders or annoys you most when searching recordings? | Free text |
| 9 | Бывало, что вы что-то пропустили или нашли слишком поздно? Что произошло? (без деталей о людях) | Have you ever missed something or found it too late? What happened? (no details about people) | Free text |
| 10 | Насколько полезно было бы, если система сама показывала моменты, где человек взял или передал предмет? | How useful would it be if the system itself showed the moments where a person picked up or handed over an item? | Scale 1–5 (1 = Useless, 5 = Very useful) |
| 11 | Доверяли бы вы таким подсказкам или всё равно пересматривали бы запись сами? Почему? | Would you trust such hints, or would you still review the recording yourself? Why? | Free text |
| 12 | Что для вас важнее всего в такой системе? (можно выбрать несколько) | What matters most to you in such a system? (several allowed) | Search speed / Few false alarms / "Before and after" video clip of the event / Ease of use / Report export / Phone notifications / Other |
| 13 | Согласны ли вы, чтобы ваши анонимные ответы использовались в дипломной работе? | Do you agree that your anonymous answers may be used in the diploma project? | Yes / No (mandatory) |

## 2. Participants

Four responses were received and three are counted.

| ID | Counted | Job (Q1) | Workplace (Q2) | Experience with CCTV (Q3) | Cameras (Q4) |
|---|---|---|---|---|---|
| R1 | yes | Storekeeper | Warehouse | More than 3 years | More than 20 |
| R2 | **no** | "Developer" (Other) | — | — | — |
| R3 | yes | Salesperson or cashier | Shopping mall | 1–3 years | 6–20 |
| R4 | yes | Security | Office | 1–3 years | 1–5 |

**R2 was excluded** because the respondent named their role as "Developer", which is not a
camera operator, and the free-text answers were only "иә/жоқ" (Kazakh for "yes/no") with no
content. R2 is not quoted and not used in any count below.

## 3. Results

Quotes are given exactly as written, including the respondents' spelling, followed by an
English translation marked *translated*.

### Q5 — when recordings are reviewed

| ID | Original | Translated |
|---|---|---|
| R1 | «В случае подозрения на кражу» | "In case of a suspected theft" |
| R3 | «В ручную» | "Manually" |
| R4 | «При потере личного имущества: сумка, куртка, зарядное устройство» | "When personal belongings are lost: a bag, a jacket, a charger" |

R3's answer describes how they review, not when, so the situation is unknown. R1 and R4
describe reviews after an incident, about an item (a theft or a lost belonging).

### Q6 — how the moment is found

| ID | Original | Translated |
|---|---|---|
| R1 | «Пересматриваю каждый раз» | "I re-watch it every time" |
| R3 | «Ускоряю» | "I speed it up" |
| R4 | «Ускоряю всю запись камеры с утра до ночи» | "I speed up the camera's whole recording from morning to night" |

No respondent mentions a search function. R3 and R4 speed up playback, and R1 re-watches.

### Q7 — time to find one moment

| Answer | Respondents |
|---|---|
| Up to 5 min | 0 |
| 5–15 min | 0 |
| 15–60 min | 1 (R4) |
| More than an hour | 2 (R1, R3) |

These are self-reported estimates, not measured times. The measurement is DIP-75 (§6).

### Q8 — what hinders the search

| ID | Original | Translated |
|---|---|---|
| R1 | «При долгом просмотре можно потерять действительно важные моменты» | "When watching for a long time you can lose the really important moments" |
| R3 | «Долго искать» | "It takes long to search" |
| R4 | «Долгое перематывание видео» | "Long rewinding of the video" |

### Q9 — missed or found too late

| ID | Original | Translated |
|---|---|---|
| R1 | «Украли один товар, пришлось пересматривать всю запись, в процессе много раз пересматривал, терял время» | "One item was stolen, I had to re-watch the whole recording, I re-watched it many times in the process, I lost time" |
| R3 | «Да бывало, использую 4х скорость, информации очень много, иногда не замечаешь» | "Yes, it happened, I use 4x speed, there is a lot of information, sometimes you don't notice" |
| R4 | «Да, бывало» | "Yes, it happened" |

All three report that it has happened. R1 and R3 connect it to the volume of footage and
to repeated or accelerated viewing.

### Q10 — usefulness of automatic pickup/handover moments (1–5)

R1 5, R3 4, R4 5. Median 5, mean 4.67 (n = 3). Respondents saw only the description in the
question, not the system.

### Q11 — trust in such hints

| ID | Original | Translated |
|---|---|---|
| R1 | «Если бы она хотя бы показывала примерно, я бы знал ориентир и подстроил» | "If it at least showed it approximately, I would know a reference point and adjust" |
| R3 | «Да, сейчас 21 век, ИИ может всё, думаю» | "Yes, it's the 21st century, AI can do anything, I think" |
| R4 | «Да» | "Yes" |

R1 would use the hint as an approximate starting point for their own review. R3's "yes"
rests on a general belief in AI, not on experience with such a system. R4's "Yes" cannot be
assigned to either option of the question (trust the hints, or still review), so it is
ambiguous.

### Q12 — what matters most (several allowed)

| Option | R1 | R3 | R4 | Count |
|---|---|---|---|---|
| Search speed | ✓ | ✓ | ✓ | 3 |
| Few false alarms | ✓ | | ✓ | 2 |
| Ease of use | ✓ | ✓ | | 2 |
| Phone notifications | ✓ | | ✓ | 2 |
| "Before and after" video clip | ✓ | | | 1 |
| Report export | ✓ | | | 1 |

R1 chose all six options, so their answer does not separate priorities. Search speed is the
only option every respondent chose.

## 4. Findings

Each finding states how many of the three respondents support it.

1. **Searching recordings is slow and manual (3 of 3).** Nobody uses a search function.
   Two estimate more than an hour per moment, and one estimates 15–60 minutes.
2. **Long viewing leads to missed moments (3 of 3 report misses).** Two connect this to the
   amount of footage and to accelerated or repeated viewing.
3. **The described situations are after-the-fact searches about an item (2 of 3: R1 theft,
   R4 lost belongings).** None of the answers describes acting on a live early warning.
   This questionnaire therefore gives no evidence for a need for *anticipation lead time*.
   It supports faster search in recorded footage.
4. **Automatically shown pickup/handover moments are rated useful (scores 5, 4, 5)**, based
   on a one-sentence description only.
5. **Trust is not established.** One respondent would use the hint as an approximate guide
   and keep reviewing, one trusts AI in general, and one answer is ambiguous.
6. **Search speed is the common priority (3 of 3).** Few false alarms, ease of use and phone
   notifications were each chosen by two respondents (one of them is R1, who chose
   everything).

## 5. Proposed changes

These are directions to test, not requirements. Each needs confirmation by DIP-75 or by
further respondents.

| Evidence | Proposed change | Status in MotionScope |
|---|---|---|
| Findings 1, 3 and 6: long manual search about an item | Keep the product focus on **finding item interactions in recorded footage**: choose the item and get who and when, then jump to the moment | Exists: object events (DIP-74) and the DIP-62 usability fixes (who/when rows, "Go to") |
| Finding 5: R1's "show approximately, I'll adjust" | Present results as **time ranges to check** with a jump to the moment, never as a verdict. Keep forecasts labelled as predictions | Partly exists: forecasts are drawn as prediction windows. Keep this wording in future screens |
| Q12: few false alarms (2 of 3) | Choose the operating point under an explicit false-alert budget and report misses and false alerts together | Error review exists (DIP-70/71, DIP-77). The budget value is still pending in [problem-validation.md](../orchestration/problem-validation.md#agree-on-thresholds-before-interpreting-results) |
| Q12: phone notifications (2 of 3) | Record as an open request. It is out of the current scope and is not backed by a described real-time situation (finding 3) | Not implemented |
| Q12: before/after clip, report export (1 of 3 each) | No change: both already exist | Alert clips and CSV/JSON export (DIP-60, DIP-62) |

## 6. Repeated SUS and timed search

**Repeated SUS = the DIP-62 usability sessions of 24 December 2026** (details in
[usability-test.md](usability-test.md#results-24-december-2026), recorded on branch
`DIP-62-usability-results`; the link shows them once that branch is merged). Three participants
outside the team (P01–P03) answered the standard SUS:

| Participant | SUS |
|---|---|
| P01 | 77.5 |
| P02 | 60.0 |
| P03 | 77.5 |
| **Mean** | **71.7** (NFR-04 target: 68) |

This SUS was measured **on the interface before the DIP-62 usability fixes; the fixes are
not yet re-checked**. The interface was `main` on 24 December 2026, without branch
`DIP-62-usability-results`. The SUS participants are students, not the operators of this
questionnaire. The tasks were adapted because no trained model is installed.

**Timed search (DIP-75) has not been conducted yet.** No measured search times exist. The
self-reported times in Q7 are not a substitute for it. The procedure is in
[search-time-study.md](search-time-study.md).

## 7. Limits

- **Three counted respondents**: a pilot, with no statistics, generalisation or
  significance.
- A written form without follow-up questions. Several answers are very short (R3 Q5,
  R4 Q9 and Q11) and could not be clarified.
- Times are self-reported. Usefulness was rated from a description, not from using the
  system.
- The respondents come from different settings (warehouse, shopping mall, office) and
  camera counts. The primary setting and operator in
  [problem-validation.md](../orchestration/problem-validation.md#agree-on-thresholds-before-interpreting-results)
  therefore stays **Pending**. Values in that table are not changed by this round.
- The SUS (§6) and this questionnaire involve different people and different questions.
  They are reported side by side, not combined.
