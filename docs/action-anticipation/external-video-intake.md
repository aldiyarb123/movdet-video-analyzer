# External recording intake · 24 December 2026

The team ran the normal YOLO/ByteTrack/pose extractor and the DIP-65 quality
check on seven publicly available examples. These runs check the input and
features. The sample footage and unreviewed label templates stay outside the
team's training and held-out evaluation sets.

The [DIP-65 CSV](../evidence/dip-65-public-video-checks.csv) covers 40 later
intake checks. The [dataset guide](datasets.md) records the download sources
and reproduction commands.

| Example | Sampled frames | Usable histories | Intake result |
|---|---:|---:|---|
| [HOH public example sequences 01–03](https://tars-home.github.io/hohdataset/#example-video-sequences) | 72 / 67 / 83 | 0 / 0 / 0 | No laptop, backpack or suitcase track on these examples |
| [Picking up a brown bag, Josh Tavernier](https://www.pexels.com/video/a-person-picking-up-a-brown-leather-backpack-11408836/) | 54 | 0 | Tracked as suitcase; no ready history |
| [Walking with a backpack, WeStarMoney Rec](https://www.pexels.com/video/person-walking-with-backpack-5099101/) | 81 | 0 | Missing pose/detections and possible track-ID change |
| [Taking a laptop out of a backpack, MART PRODUCTION](https://www.pexels.com/video/a-student-taking-books-and-a-laptop-out-of-his-backpack-8472407/) | 477 | 33 | Passed the feature-history check; hold for technical demonstration |
| [Packing a suitcase, Monstera Production](https://www.pexels.com/video/a-person-packing-up-her-things-5380083/) | 173 | 0 | No supported target track |

A usable history is a ready person–object candidate with enough contiguous
feature samples. The count is per candidate, so it does not measure the
number of confirmed actions. A QC pass is followed by event and contact-frame
review. Pexels examples are credited and covered by the
[Pexels license](https://www.pexels.com/license/). The HOH examples are displayed
on the authors' project page. Access to the full HOH archive requires contacting
the authors. [Zenodo handover dataset](https://zenodo.org/records/7767535) is
another candidate for a separate external benchmark after checking object
classes and the original views.

For a new sample, use `aa_prepare_recording --source public` with a fresh
diagnostic data root and run `aa_recording_qc` on the features and tracks from
the same extraction. Use the team pilot for final measurement, with its own
reviewed labels and frozen session splits.
