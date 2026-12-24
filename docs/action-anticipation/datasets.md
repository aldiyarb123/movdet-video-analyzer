# MotionScope datasets

The repository ships the [synthetic pilot](examples/synthetic-pilot/) and the
[DIP-65 CSV with 40 external video checks](../evidence/dip-65-public-video-checks.csv).
Store public downloads and team recordings under local `data/`. Keep generated
features, results and weights in local storage.

## Run the synthetic pilot

Clone the repository, switch to this branch if the pull request is still open,
and run these commands from the repository root with Python 3.12.

```bash
git clone https://github.com/aldiyarb123/movdet-video-analyzer.git
cd movdet-video-analyzer
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-ml.txt
```

```bash
pilot=docs/action-anticipation/examples/synthetic-pilot
python -m src.data.aa_build --config "$pilot/dataset.json"
OMP_NUM_THREADS=1 python -m src.training.aa_gru --config "$pilot/train.json"
```

The 12 silent H.264 videos show backpack pickup, handover and reaching without
contact. The package includes the manifest, event labels and causal features
from the scripted scenes. Separate sessions provide six training and six
validation takes. The full build yields 990 windows per split. Look in
`out/synthetic-pilot/gru/<run-id>/` for the report, validation operating points,
error list and model artifact. The artifact has purpose `test_fixture`.
Use the [n8n guide](../../n8n/README.md) to run the workflow with its built-in
diagnostic fixture or to point the real workflow at a reviewed RGB dataset.

To upload a pilot clip in the app, follow the [local startup guide](../../README.md)
and choose a file from `videos/`. The bundled features come from the scene
geometry. A fresh run through YOLO can lose the stylized backpack.

## Download public examples

| Source | How to obtain a sample | MotionScope use |
|---|---|---|
| BEHAVE | Follow the raw-video link under Updates and select Date01. Locate `Date01_Sub01_backpack_hand.2.color.mp4` in the raw RGB videos. [Official downloads and research license](https://virtualhumans.mpi-inf.mpg.de/behave/license.html) | One verified backpack pickup had seven usable windows before contact at the 1 s horizon. |
| Cornell handovers | Download and unpack **Bimanual Handovers Dataset.zip**. Select a Kinect RGB stream for a laptop or bag transfer, such as the Kinect 1 view of `P07_P08_double_laptop`. [Zenodo record](https://zenodo.org/records/7767535) | The checked handover clips lacked enough usable pre-contact history for this configuration. |
| MEVA | Pick clips from the AWS `examples/` prefix. List the keys with `aws s3 ls s3://mevadata-public-01/examples/ --recursive --no-sign-request`. Copy the selected key with `aws s3 cp s3://mevadata-public-01/<key> data/external-input/<filename> --no-sign-request`. [Official download instructions](https://mevadata.org/resources/README-meva-kf1-data.html) | A suitcase track passed automatic QC in one example. Visual review placed it away from the transferred item. |
| HOH | Use the public examples on the project page. Contact the authors for the full release. [Project and access instructions](https://tars-home.github.io/hohdataset/#example-video-sequences) | Three checked examples yielded zero usable target histories. |
| Something-Something V2 | Download the two video archives and label package. Extract them with the publisher's instructions and look up *Pretending to pick something up* in the labels. [Official archive and instructions](https://www.qualcomm.com/developer/software/something-something-v-2-dataset/downloads) | The two checked examples showed a ball and a carton close up. Neither supplied a usable target history. |
| Pexels demo | Use **Free download** on the laptop clip and upload it through MotionScope's local web UI for playback, tracking and export. See the earlier intake report for the three other stock examples. [MART PRODUCTION video](https://www.pexels.com/video/a-student-taking-books-and-a-laptop-out-of-his-backpack-8472407/) · [Pexels terms](https://www.pexels.com/terms-of-service/) | Application demonstration. |

The [earlier intake notes](external-video-intake.md) cover seven additional
examples. The CSV records individual clips, camera views and trims. A
`keep` verdict means the detector produced usable feature history. Review the
actor and object boxes against the source before accepting an action label.

## Run recording quality checks on a downloaded video

Save a selected RGB clip as `data/external-input/sample.mp4`, using the original
extension if it is different. This example checks a laptop. Adjust the target
class for a backpack or suitcase. Use a new source ID or intake folder for a
second extraction.

```bash
mkdir -p data/external-input
input=data/external-input/sample.mp4
intake=data/external-intake/sample-01
python -m src.data.aa_prepare_recording "$input" \
  --dataset-root "$intake" --source-id sample-01 --session-id external-01 \
  --source public --split test --data-kind real_rgb --device cpu
python -m src.data.aa_recording_qc --source-id sample-01 \
  --features "$intake/features/sample-01.jsonl" \
  --tracks "$intake/tracks/sample-01.json" --target-class laptop \
  --out "$intake/qc/sample-01.json"
```

On the first run Ultralytics downloads the detector and pose checkpoints.
Check `verdict`, `reasons`, `target_tracks` and `candidates` in the report.
For a manually reviewed episode, pass `--reviewed-labels` with the reviewed
label file and `--horizon-s 1` to check the matching pre-contact history.
Follow the [recording-to-training guide](recording-to-training.md) for
participant and object IDs, annotation review and independent splits.

## Other benchmarks and references

- **CDnet 2014.** Download and extract the 2014 dataset so that
  `data/cdnet2014/dataset/lowFramerate/tramCrossroad_1fps/` contains
  `input/`, `groundtruth/` and the ROI files. From the repository root,
  run the DIP-20 foreground-motion evaluation. [Dataset](https://changedetection.vitalab.usherbrooke.ca/dataset2014/) · [DIP-20 command record](../evidence/dip-20-first-results.md)

  ```bash
  python -m src.evaluation.cdnet_cli data/cdnet2014/dataset \
    lowFramerate tramCrossroad_1fps --max-frames 450
  ```

- **MOT17 and MOT20.** Download the desired archive from the benchmark page.
  To run visual tracking on an image sequence, encode its `img1/` files as
  an MP4 with FFmpeg using the frame rate from `seqinfo.ini`. Then run
  `python -m src.vision.detector_tracker data/mot20/sample.mp4 --classes person --device cpu --out out/mot20-tracks.json`.
  The CLI exports tracks for inspection. The full MOTChallenge scoring protocol
  is described by the benchmark. [MOT17 archive](https://motchallenge.net/data/MOT17/) · [MOT20 archive](https://motchallenge.net/data/MOT20/)
- **SoccerNet-Tracking.** Follow the download and access instructions in the
  development kit linked on the task page. An available MP4 can be used with
  the same tracking command. The project cites this benchmark in its literature
  review. [SoccerNet task](https://www.soccer-net.org/tasks/tracking)
- **COCO and COCO Pose.** Ultralytics supplies the pretrained YOLO11 model
  weights the pipeline uses for object and pose inference. Follow the dataset
  documentation to download images and labels for separate detector or pose
  experiments. [YOLO11](https://docs.ultralytics.com/models/yolo11/) · [COCO detection](https://docs.ultralytics.com/datasets/detect/coco/) · [COCO keypoints](https://docs.ultralytics.com/datasets/pose/coco/)
