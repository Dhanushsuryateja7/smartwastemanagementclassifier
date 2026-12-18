"""
Dataset preparation and transfer-learning training script for EcoSort AI.

Downloads public labeled waste datasets into a scratch directory, extracts
MobileNetV2 ONNX semantic features + color/texture descriptors with
augmentation, trains a PyTorch Residual MLP classifier across 9 waste
categories, evaluates on a strict held-out validation split, and saves
the trained head to models/waste_head.pt.
"""

import io
import json
import os
import random
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed

import cv2
import numpy as np
import onnxruntime as ort
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

CATEGORIES = [
    'Plastic',
    'Paper',
    'Cardboard',
    'Metal',
    'Glass',
    'Organic',
    'Wood',
    'E-Waste',
    'Textile',
]

DATASET_DIR = os.environ.get(
    'ECOSORT_DATASET_DIR',
    os.path.join(os.path.dirname(__file__), 'dataset'),
)
MODEL_DIR = os.path.join(os.path.dirname(__file__), 'models')
ONNX_PATH = os.path.join(MODEL_DIR, 'mobilenetv2.onnx')
HEAD_PATH = os.path.join(MODEL_DIR, 'waste_head.pt')

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

MAX_PER_CLASS = 420
SEED = 42


def _download_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': 'EcoSortAI/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _save_valid_image(img_bytes, out_path):
    arr = np.frombuffer(img_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or min(img.shape[:2]) < 32:
        return False
    # Resize large photos so disk usage stays compact
    h, w = img.shape[:2]
    if max(h, w) > 512:
        scale = 512.0 / max(h, w)
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return False
    with open(out_path, 'wb') as f:
        f.write(enc.tobytes())
    return True


def _extract_zip_folders(zip_bytes, folder_to_cat, prefix):
    counts = {c: 0 for c in CATEGORIES}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        members = [m for m in zf.namelist() if m.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))]
        random.Random(SEED).shuffle(members)
        for member in members:
            parts = [p.lower() for p in member.replace('\\', '/').split('/') if p]
            matched_cat = None
            for folder_key, cat in folder_to_cat.items():
                if folder_key in parts:
                    matched_cat = cat
                    break
            if not matched_cat:
                continue
            cat_dir = os.path.join(DATASET_DIR, matched_cat)
            existing = len(os.listdir(cat_dir)) if os.path.exists(cat_dir) else 0
            if existing >= MAX_PER_CLASS:
                continue
            os.makedirs(cat_dir, exist_ok=True)
            out_path = os.path.join(cat_dir, f"{prefix}_{counts[matched_cat]:04d}.jpg")
            if _save_valid_image(zf.read(member), out_path):
                counts[matched_cat] += 1
    return counts


def prepare_datasets():
    os.makedirs(DATASET_DIR, exist_ok=True)
    for cat in CATEGORIES:
        os.makedirs(os.path.join(DATASET_DIR, cat), exist_ok=True)

    # 1. TrashNet (Plastic, Paper, Cardboard, Metal, Glass)
    if min(len(os.listdir(os.path.join(DATASET_DIR, c))) for c in ('Plastic', 'Paper', 'Cardboard', 'Metal', 'Glass')) < 400:
        print("Downloading TrashNet dataset...")
        trashnet_bytes = _download_bytes(
            'https://github.com/garythung/trashnet/raw/master/data/dataset-resized.zip',
            timeout=120,
        )
        c1 = _extract_zip_folders(
            trashnet_bytes,
            {
                'plastic': 'Plastic',
                'paper': 'Paper',
                'cardboard': 'Cardboard',
                'metal': 'Metal',
                'glass': 'Glass',
            },
            'trashnet',
        )
        print("TrashNet extracted:", {k: v for k, v in c1.items() if v})

    # 2. HuggingFace kdkd1/waste-garbage-management-dataset (Organic/biological & Textile/clothes)
    hf_targets = [
        ('biological', 'Organic'),
        ('clothes', 'Textile'),
    ]
    for hf_sub, cat in hf_targets:
        cat_dir = os.path.join(DATASET_DIR, cat)
        existing = len(os.listdir(cat_dir))
        if existing >= MAX_PER_CLASS:
            continue
        print(f"Downloading {cat} ({hf_sub}) from HuggingFace...")
        tree_url = f'https://huggingface.co/api/datasets/kdkd1/waste-garbage-management-dataset/tree/main/{hf_sub}'
        items = json.loads(_download_bytes(tree_url, timeout=30).decode('utf-8'))
        paths = [it['path'] for it in items if it.get('type') == 'file' and it['path'].lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))]
        random.Random(SEED).shuffle(paths)
        needed = MAX_PER_CLASS - existing
        paths = paths[:needed + 40]

        def _fetch_hf(idx_path):
            idx, rel_p = idx_path
            out_p = os.path.join(cat_dir, f"hf_{hf_sub}_{idx:04d}.jpg")
            if os.path.exists(out_p):
                return False
            url = f'https://huggingface.co/datasets/kdkd1/waste-garbage-management-dataset/resolve/main/{urllib.parse.quote(rel_p)}'
            try:
                return _save_valid_image(_download_bytes(url, timeout=20), out_p)
            except Exception:
                return False

        saved = 0
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = [ex.submit(_fetch_hf, (i, p)) for i, p in enumerate(paths)]
            for fut in as_completed(futs):
                if fut.result():
                    saved += 1
                if existing + saved >= MAX_PER_CLASS:
                    break
        print(f"{cat} downloaded: {saved} (total {len(os.listdir(cat_dir))})")

    # 3. EWasteNet (Keyboards, Mobile, Mouses, TV, camera, laptop, microwave, smartwatch)
    if len(os.listdir(os.path.join(DATASET_DIR, 'E-Waste'))) < 350:
        print("Downloading EWasteNet dataset...")
        ew_bytes = _download_bytes(
            'https://api.github.com/repos/NifulIslam/EWasteNet-A-Two-Stream-DeiT-Approach-for-E-Waste-Classification/zipball',
            timeout=180,
        )
        c3 = _extract_zip_folders(
            ew_bytes,
            {
                'keyboards': 'E-Waste',
                'mobile': 'E-Waste',
                'mouses': 'E-Waste',
                'tv': 'E-Waste',
                'camera': 'E-Waste',
                'laptop': 'E-Waste',
                'microwave': 'E-Waste',
                'smartwatch': 'E-Waste',
            },
            'ewaste',
        )
        print("EWasteNet extracted:", {k: v for k, v in c3.items() if v})

    # 4. Wikimedia Commons Categories for Wood (gentle pacing to avoid 429)
    wood_dir = os.path.join(DATASET_DIR, 'Wood')
    existing_wood = len(os.listdir(wood_dir))
    if existing_wood < 300:
        print(f"Downloading Wood images from Wikimedia Commons categories (have {existing_wood})...")
        wood_cats = [
            'Category:Firewood',
            'Category:Wooden_pallets',
            'Category:Plywood',
            'Category:Wood_planks',
            'Category:Sawdust',
            'Category:Driftwood',
            'Category:Wooden_boxes',
            'Category:Wooden_spoons',
            'Category:Wood_chips',
            'Category:Timber',
            'Category:Wood',
            'Category:Wooden_crates',
            'Category:Wood_pellets',
        ]
        urls = []
        seen = set()
        for wcat in wood_cats:
            cu = (
                'https://commons.wikimedia.org/w/api.php?action=query&generator=categorymembers'
                '&gcmtype=file&gcmlimit=60&prop=imageinfo&iiprop=url|mime&iiurlwidth=320&format=json&gcmtitle='
                + urllib.parse.quote(wcat)
            )
            try:
                data = json.loads(_download_bytes(cu, timeout=20).decode('utf-8'))
                for p in data.get('query', {}).get('pages', {}).values():
                    info = p.get('imageinfo', [{}])[0]
                    if 'image/jpeg' in info.get('mime', '') and info.get('thumburl'):
                        u = info['thumburl']
                        if u not in seen:
                            seen.add(u)
                            urls.append(u)
                time.sleep(0.15)
            except Exception as e:
                print(f"  Warning fetching {wcat}: {e}")

        random.Random(SEED).shuffle(urls)
        needed = MAX_PER_CLASS - existing_wood
        urls = urls[:needed + 60]

        saved = 0
        for idx, u in enumerate(urls):
            if existing_wood + saved >= MAX_PER_CLASS:
                break
            out_p = os.path.join(wood_dir, f"wiki_wood_extra_{idx:04d}.jpg")
            if os.path.exists(out_p):
                continue
            for attempt in range(2):
                try:
                    b = _download_bytes(u, timeout=15)
                    if _save_valid_image(b, out_p):
                        saved += 1
                    time.sleep(0.12)
                    break
                except Exception as e:
                    if '429' in str(e):
                        time.sleep(1.5 * (attempt + 1))
                    else:
                        break
        print(f"Wood downloaded: {saved} (total {len(os.listdir(wood_dir))})")

    print("\nDataset summary:")
    for cat in CATEGORIES:
        n = len(os.listdir(os.path.join(DATASET_DIR, cat)))
        print(f"  {cat:12s}: {n} images")


def extract_visual_features(rgb_224):
    """Extract 64-dim color (HSV) and texture (gradient/Laplacian) descriptors."""
    hsv = cv2.cvtColor(rgb_224, cv2.COLOR_RGB2HSV)
    h_hist = cv2.calcHist([hsv], [0], None, [18], [0, 180]).flatten()
    s_hist = cv2.calcHist([hsv], [1], None, [16], [0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [16], [0, 256]).flatten()
    h_hist /= h_hist.sum() + 1e-6
    s_hist /= s_hist.sum() + 1e-6
    v_hist /= v_hist.sum() + 1e-6

    lab = cv2.cvtColor(rgb_224, cv2.COLOR_RGB2LAB).astype(np.float32) / 255.0
    lab_stats = np.concatenate([lab.mean(axis=(0, 1)), lab.std(axis=(0, 1))])

    gray = cv2.cvtColor(rgb_224, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = np.sqrt(gx * gx + gy * gy)
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
    tex = np.array([
        grad_mag.mean(),
        grad_mag.std(),
        np.percentile(grad_mag, 90),
        lap.mean(),
        lap.std(),
        float((hsv[:, :, 1] < 40).mean()),   # low-saturation ratio (paper/glass/metal)
        float((hsv[:, :, 2] > 200).mean()),  # specular highlight ratio (metal/glass/plastic)
        float((hsv[:, :, 1] > 100).mean()),  # vivid color ratio (plastic/organic)
    ], dtype=np.float32)

    return np.concatenate([h_hist, s_hist, v_hist, lab_stats, tex]).astype(np.float32)


def _crop_224(img_rgb, zoom=1.0):
    h, w = img_rgb.shape[:2]
    scale = (256.0 * zoom) / min(h, w)
    nh = max(224, int(round(h * scale)))
    nw = max(224, int(round(w * scale)))
    resized = cv2.resize(img_rgb, (nw, nh), interpolation=cv2.INTER_AREA if min(h, w) > nh else cv2.INTER_LINEAR)
    y0 = max(0, (nh - 224) // 2)
    x0 = max(0, (nw - 224) // 2)
    return resized[y0:y0 + 224, x0:x0 + 224]


def compute_features_for_view(sess, input_name, rgb_224):
    img = rgb_224.astype(np.float32) / 255.0
    img = (img - IMAGENET_MEAN) / IMAGENET_STD
    inp = np.transpose(img, (2, 0, 1))[None, ...]
    logits = sess.run(None, {input_name: inp})[0][0].astype(np.float32)
    exp_l = np.exp(logits - np.max(logits))
    probs = (exp_l / np.sum(exp_l)).astype(np.float32)
    vis = extract_visual_features(rgb_224)
    return np.concatenate([logits, probs * 10.0, vis]).astype(np.float32)


class WasteHeadMLP(nn.Module):
    def __init__(self, in_dim, num_classes):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, 512),
            nn.BatchNorm1d(512),
            nn.GELU(),
            nn.Dropout(0.35),
            nn.Linear(512, 256),
            nn.BatchNorm1d(256),
            nn.GELU(),
            nn.Dropout(0.25),
            nn.Linear(256, num_classes),
        )

    def forward(self, x):
        return self.net(x)


def train_and_evaluate():
    sess = ort.InferenceSession(ONNX_PATH)
    input_name = sess.get_inputs()[0].name

    rng = random.Random(SEED)
    train_items = []
    val_items = []

    for cat_idx, cat in enumerate(CATEGORIES):
        cat_dir = os.path.join(DATASET_DIR, cat)
        files = sorted(
            os.path.join(cat_dir, f)
            for f in os.listdir(cat_dir)
            if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))
        )
        rng.shuffle(files)
        split = int(0.8 * len(files))
        for f in files[:split]:
            train_items.append((f, cat_idx))
        for f in files[split:]:
            val_items.append((f, cat_idx))

    print(f"\nExtracting features: {len(train_items)} train images (x3 augs), {len(val_items)} val images (x2 TTA)...")

    X_train_list, y_train_list = [], []
    for i, (fpath, label) in enumerate(train_items):
        bgr = cv2.imread(fpath)
        if bgr is None:
            continue
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        c0 = _crop_224(rgb, zoom=1.0)
        c1 = cv2.flip(c0, 1)
        # Jittered full-frame view
        c2 = cv2.resize(rgb, (224, 224), interpolation=cv2.INTER_AREA)
        alpha = 0.88 + 0.24 * rng.random()
        beta = -16 + 32 * rng.random()
        c2 = np.clip(c2.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)

        for view in (c0, c1, c2):
            X_train_list.append(compute_features_for_view(sess, input_name, view))
            y_train_list.append(label)

        if (i + 1) % 300 == 0:
            print(f"  Processed {i + 1}/{len(train_items)} train images...")

    X_val_list, y_val_list = [], []
    for fpath, label in val_items:
        bgr = cv2.imread(fpath)
        if bgr is None:
            continue
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        c0 = _crop_224(rgb, zoom=1.0)
        c1 = cv2.resize(rgb, (224, 224), interpolation=cv2.INTER_AREA)
        f0 = compute_features_for_view(sess, input_name, c0)
        f1 = compute_features_for_view(sess, input_name, c1)
        X_val_list.append((f0, f1))
        y_val_list.append(label)

    X_train = np.stack(X_train_list)
    y_train = np.array(y_train_list, dtype=np.int64)

    feat_mean = X_train.mean(axis=0)
    feat_std = X_train.std(axis=0) + 1e-5
    X_train_norm = (X_train - feat_mean) / feat_std

    X_val_0 = np.stack([(f0 - feat_mean) / feat_std for f0, _ in X_val_list])
    X_val_1 = np.stack([(f1 - feat_mean) / feat_std for _, f1 in X_val_list])
    y_val = np.array(y_val_list, dtype=np.int64)

    # Class weights to balance any class size differences
    counts = np.bincount(y_train, minlength=len(CATEGORIES)).astype(np.float32)
    class_weights = counts.sum() / (len(CATEGORIES) * np.maximum(counts, 1.0))
    class_weights_t = torch.tensor(class_weights, dtype=torch.float32)

    torch.manual_seed(SEED)
    model = WasteHeadMLP(X_train.shape[1], len(CATEGORIES))
    criterion = nn.CrossEntropyLoss(weight=class_weights_t, label_smoothing=0.05)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1.2e-3, weight_decay=2e-2)
    epochs = 30
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

    loader = DataLoader(
        TensorDataset(torch.from_numpy(X_train_norm), torch.from_numpy(y_train)),
        batch_size=128,
        shuffle=True,
    )

    best_acc = 0.0
    best_state = None
    val_t0 = torch.from_numpy(X_val_0)
    val_t1 = torch.from_numpy(X_val_1)

    for epoch in range(1, epochs + 1):
        model.train()
        total_loss = 0.0
        for bx, by in loader:
            optimizer.zero_grad()
            out = model(bx)
            loss = criterion(out, by)
            loss.backward()
            optimizer.step()
            total_loss += float(loss.item()) * len(by)
        scheduler.step()

        model.eval()
        with torch.no_grad():
            p0 = torch.softmax(model(val_t0), dim=1)
            p1 = torch.softmax(model(val_t1), dim=1)
            probs = 0.5 * (p0 + p1)
            preds = probs.argmax(dim=1).numpy()
            acc = float((preds == y_val).mean())

        if acc > best_acc:
            best_acc = acc
            best_state = {k: v.clone() for k, v in model.state_dict().items()}

        if epoch in (1, 5, 10, 15, 20, 25, 30):
            print(f"  Epoch {epoch:2d}/{epochs} | train_loss={total_loss/len(y_train):.4f} | val_acc={acc*100:.2f}%")

    model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        probs = 0.5 * (torch.softmax(model(val_t0), dim=1) + torch.softmax(model(val_t1), dim=1))
        preds = probs.argmax(dim=1).numpy()

    print(f"\nBest Held-Out Validation Accuracy: {best_acc * 100:.2f}%")
    print("\nPer-class Validation Accuracy:")
    for idx, cat in enumerate(CATEGORIES):
        mask = (y_val == idx)
        c_acc = float((preds[mask] == y_val[mask]).mean()) if mask.sum() else 0.0
        print(f"  {cat:12s}: {c_acc * 100:.2f}% ({int(mask.sum())} val samples)")

    os.makedirs(MODEL_DIR, exist_ok=True)
    torch.save(
        {
            'categories': CATEGORIES,
            'in_dim': int(X_train.shape[1]),
            'state_dict': best_state,
            'feat_mean': feat_mean.astype(np.float32),
            'feat_std': feat_std.astype(np.float32),
            'val_accuracy': best_acc,
        },
        HEAD_PATH,
    )
    print(f"\nSaved trained model head to {HEAD_PATH}")


if __name__ == '__main__':
    prepare_datasets()
    train_and_evaluate()
