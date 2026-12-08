# LOCO pallet-counting dataset: how to build it on your machine

LOCO's boxes are in the COCO json, not on the photos. `build_loco_dataset.py` reads that json and cuts crops whose
label is the number of pallets in the crop. The crop list (`loco_recipe/recipe.jsonl`) was computed from the real
annotations, so you only need to run the `render` step against your image folder.

## Run
```bash
pip install pillow datasets          # datasets is only needed for the .parquet files
cd data_prep
python build_loco_dataset.py render \
    --recipe loco_recipe/recipe.jsonl \
    --dataset-root /path/to/dataset \          # the folder that contains subset-1 ... subset-5
    --out data_out --splits train val
```
Expected output: `rendered 3400 crops; missing source images for 0; size-mismatch images 0`.
If "missing" is more than a handful, `--dataset-root` is wrong or some images are not downloaded.
`--splits test` renders the 400 test crops. Do that once, at the end.

Re-planning from scratch (optional, same seed): `python build_loco_dataset.py plan --coco loco/rgb/loco-all-v1.json --out my_recipe`.
Python's random stream can differ between Python versions, so treat `loco_recipe/recipe.jsonl` as the source of truth.

## What you get in `data_out/`
| File | Use |
|---|---|
| `train.parquet`, `val.parquet` | Upload to Unsloth Studio. Columns: `image`, `instruction`, `output`, `id` |
| `train.jsonl`, `val.jsonl` | Same rows with image paths, for code-based training |
| `*_meta.jsonl` | Kind (positive, confuser, background), source image, window, scale per crop |
| `qa/train_contact_sheet.jpg` | **Look at this first.** Green boxes = pallets counted. Blue = look-alikes |
| `dataset_card.md` | Counts, parameters, recipe hash. Paste into the report |

## Check before training
1. Open `qa/train_contact_sheet.jpg`. Every green box must sit on a real pallet. If boxes are shifted, stop and tell me.
2. In the `n=0` crops (background, confuser), no pallet should be clearly visible. A few unannotated pallets are possible.
3. Open ~10 random crops from `data_out/images/train`. Pallets should look sharp, not heavily upscaled.

## Unsloth Studio
Dataset: upload `train.parquet`. If the column-mapping dialog appears, map `instruction` to instruction, `output` to output,
`image` to image. Format: auto. Method: QLoRA (4-bit). Start with rank 16, alpha 16, learning rate 1e-4, 1 epoch, context 2048,
vision layers off. Judge by validation, not by the absolute loss value (multimodal loss starts high).

## The rules that define the labels
- Split by capture environment: train = subsets 2, 3, 5; val = subset 1; test = subset 4.
- A pallet counts if at least 60% of its box is inside the crop. A crop is dropped if a pallet is cut between 15% and 60%, or a tiny pallet sits in it.
- Positive crops are centred on pallets with a short side of at least 96 px. Count targets: 1 (35%), 2 (25%), 3 (20%), 4 (10%), 5 (5%), 6 (5%).
- Hard negatives are centred on small load carriers, stillages, pallet trucks and forklifts and contain zero pallets. Background crops contain no pallet.
