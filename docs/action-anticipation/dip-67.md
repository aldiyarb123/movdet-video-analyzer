# DIP-67 · Annotation agreement across the pilot

1. Two different annotators label each take independently in the viewer. Both compare the exact same source video using its original FPS. Include an explicit no-event episode on negatives.
2. Save the DIP-76 comparison JSON for each of the nine distinct takes before resolving disagreements. Keep these exports in the team's private evidence folder.
3. Generate the take register.

   ```bash
   python -m src.data.aa_agreement private/comparisons/*.json --out out/dip-67
   ```

   `agreement.csv` contains one row per matched or unmatched episode, including both actions and outcomes. A positive target delta means annotator B marked a later frame. Pickup uses first contact and handover uses receiver contact. The frame columns stay empty for a no-event episode or a pair that disagrees on action or completion. `summary.json` records coverage and per-take results. Verify `complete` and keep both independent exports in the evidence folder.
4. Resolve conflicts with the original frames and save the separately reviewed label for training. Record who labelled and reviewed each take in the existing shoot register. A file hash distinguishes byte-identical copies. The register establishes who worked independently.

The repository example exercises the format. The nine pilot measurements require two saved label exports per recorded take.
