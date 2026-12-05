import os
import re
import cv2
import numpy as np

# Define 9 Waste Categories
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

# Recycling Instructions
INSTRUCTIONS = {
    'Plastic': {
        'recycling_method': 'Rinse and dry. Place in the yellow plastic recycling bin.',
        'disposal_tip': 'Remove caps/labels if required locally. Flatten bottles to save bin space.',
        'environmental_impact': 'Reduces microplastic pollution and saves fossil fuel resources.'
    },
    'Paper': {
        'recycling_method': 'Keep clean and dry. Place in the blue paper recycling bin.',
        'disposal_tip': 'Exclude greasy or food-stained paper (compost soiled paper towels instead).',
        'environmental_impact': 'Saves trees, cuts water usage, and reduces landfill volume.'
    },
    'Cardboard': {
        'recycling_method': 'Flatten boxes and keep dry. Place in the blue cardboard bin.',
        'disposal_tip': 'Remove packing tape and polystyrene inserts before flattening.',
        'environmental_impact': 'Recycling 1 ton of cardboard saves over 9 cubic yards of landfill space.'
    },
    'Metal': {
        'recycling_method': 'Rinse cans thoroughly. Place in the silver/metal recycling bin.',
        'disposal_tip': 'Crush aluminum cans to save space; keep sharp lids tucked inside cans.',
        'environmental_impact': 'Metal recycling uses up to 95% less energy than mining virgin ore.'
    },
    'Glass': {
        'recycling_method': 'Rinse bottles and jars. Place in the glass recycling bin.',
        'disposal_tip': 'Remove metal lids (recycle separately). Do not mix ceramics or mirrors.',
        'environmental_impact': 'Glass is 100% endlessly recyclable without any loss in purity or quality.'
    },
    'Organic': {
        'recycling_method': 'Compost locally or place in the green organic waste bin.',
        'disposal_tip': 'Keep out plastic bags, stickers, and synthetic liners unless certified compostable.',
        'environmental_impact': 'Prevents landfill methane emissions and creates nutrient-rich compost.'
    },
    'Wood': {
        'recycling_method': 'Take untreated scrap wood to a timber/green-waste drop-off or reuse.',
        'disposal_tip': 'Separate painted, varnished, or pressure-treated wood from clean lumber.',
        'environmental_impact': 'Diverting scrap wood supports mulching, particleboard reuse, and carbon storage.'
    },
    'E-Waste': {
        'recycling_method': 'Drop off at a certified e-waste collection point—never put in regular bins.',
        'disposal_tip': 'Wipe personal data and remove loose lithium batteries before recycling.',
        'environmental_impact': 'Prevents toxic heavy metals from leaching and recovers gold, copper, and rare earths.'
    },
    'Textile': {
        'recycling_method': 'Donate wearable items or place worn fabric in a textile recycling bin.',
        'disposal_tip': 'Keep textiles clean, dry, and bagged so fibers are not ruined by moisture.',
        'environmental_impact': 'Extends garment lifecycles and slashes water and dye pollution.'
    },
}

# ImageNet-1000 class names -> 9 Waste categories (space-normalized lowercase)
IMAGENET_TO_WASTE = {
    'Plastic': [
        'water bottle', 'pop bottle', 'pill bottle', 'water jug',
        'soap dispenser', 'lotion', 'sunscreen', 'hair spray',
        'plastic bag', 'nipple', 'diaper', 'syringe', 'measuring cup',
        'bucket', 'tub', 'oil filter', 'shower curtain',
        'ballpoint', 'fountain pen', 'rubber eraser', 'pencil sharpener',
        'paintbrush', 'toothbrush', 'hair slide', 'ping-pong ball',
        'golf ball', 'tennis ball', 'balloon', 'lens cap', 'swab', 'band aid',
        'gasmask', 'oxygen mask', 'crash helmet', 'football helmet', 'cup'
    ],
    'Paper': [
        'envelope', 'packet', 'book jacket', 'comic book', 'notebook',
        'binder', 'menu', 'paper towel', 'toilet tissue',
        'crossword puzzle', 'jigsaw puzzle', 'file', 'newspaper',
        'magazine', 'poster', 'postcard', 'folder', 'paper',
        'shopping bag', 'grocery bag'
    ],
    'Cardboard': [
        'carton', 'cardboard', 'pencil box', 'box', 'hamper'
    ],
    'Metal': [
        'bottlecap', 'milk can', 'can opener', 'ashcan', 'steel drum',
        'safety pin', 'padlock', 'combination lock', 'chain',
        'chainlink fence', 'chain mail', 'nail', 'screw', 'screwdriver',
        'hammer', 'hatchet', 'cleaver', 'corkscrew', 'hook', 'tin can',
        'pop can', 'soda can', 'can', 'aluminum', 'steel', 'iron',
        'brass', 'copper', 'alloy', 'foil', 'wire', 'coil', 'thimble',
        'spindle', 'power drill', 'shovel', 'pick', 'scale', 'safe',
        'barbell', 'dumbbell', 'frying pan', 'wok', 'dutch oven',
        'crock pot', 'caldron', 'coffeepot', 'teapot', 'waffle iron',
        'ladle', 'spatula', 'strainer', 'cocktail shaker', 'saltshaker',
        'disk brake', 'radiator', 'shopping cart', 'tripod', 'whistle',
        'chime', 'gong', 'lighter', 'buckle', 'revolver', 'rifle',
        'assault rifle', 'cannon', 'shield', 'cuirass', 'breastplate',
        'pot', 'pan'
    ],
    'Glass': [
        'beer bottle', 'wine bottle', 'whiskey jug', 'beer glass',
        'goblet', 'vase', 'hourglass', 'perfume', 'loupe', 'petri dish',
        'sunglass', 'sunglasses', 'car mirror', 'beaker'
    ],
    'Organic': [
        'banana', 'apple', 'granny smith', 'custard apple', 'orange', 'lemon',
        'strawberry', 'pineapple', 'fig', 'pomegranate', 'jackfruit', 'mushroom',
        'agaric', 'bolete', 'coral fungus', 'earthstar', 'gyromitra',
        'hen-of-the-woods', 'stinkhorn', 'broccoli', 'cauliflower', 'cucumber',
        'bell pepper', 'artichoke', 'cardoon', 'head cabbage', 'zucchini',
        'acorn squash', 'butternut squash', 'spaghetti squash', "jack-o'-lantern",
        'corn', 'ear', 'acorn', 'buckeye', 'hip', 'rapeseed', 'mashed potato',
        'french loaf', 'bagel', 'pretzel', 'pizza', 'cheeseburger', 'hotdog',
        'meat loaf', 'burrito', 'taco', 'potpie', 'hot pot', 'guacamole',
        'carbonara', 'consomme', 'trifle', 'ice cream', 'ice lolly',
        'chocolate sauce', 'dough', 'eggnog', 'espresso', 'red wine',
        'hay', 'straw', 'leaf', 'flower', 'daisy', 'rose', 'sunflower',
        "yellow lady's slipper", 'honeycomb', 'food', 'fruit', 'vegetable',
        'organic', 'plant', 'compost'
    ],
    'Wood': [
        'timber', 'lumber', 'wood', 'wooden spoon', 'matchstick', 'barrel',
        'rain barrel', 'crate', 'park bench', 'rocking chair', 'folding chair',
        'dining table', 'desk', 'wardrobe', 'bookcase', 'totem pole',
        'paddle', 'canoe', 'violin', 'cello', 'acoustic guitar', 'banjo',
        'harp', 'marimba', 'upright', 'cradle', 'crib', 'dogsled',
        'barrow', 'thatch', 'wooden', 'plywood', 'sawdust', 'firewood'
    ],
    'E-Waste': [
        'laptop', 'desktop computer', 'hand-held computer', 'monitor', 'screen',
        'television', 'cellular telephone', 'ipod', 'computer keyboard',
        'typewriter keyboard', 'mouse', 'remote control', 'joystick',
        'printer', 'photocopier', 'projector', 'oscilloscope', 'modem',
        'loudspeaker', 'microphone', 'cassette', 'cassette player',
        'cd player', 'tape player', 'radio', 'polaroid camera',
        'reflex camera', 'hard disc', 'space bar', 'switch', 'microwave',
        'toaster', 'hand blower', 'vacuum', 'washer', 'dishwasher',
        'sewing machine', 'refrigerator', 'stove', 'espresso maker',
        'digital watch', 'digital clock', 'pay-phone', 'battery', 'circuit'
    ],
    'Textile': [
        'jersey', 'sweatshirt', 'trench coat', 'jean', 'cardigan', 'kimono',
        'abaya', 'gown', 'academic gown', 'apron', 'bib', 'bikini',
        'bow tie', 'windsor tie', 'cloak', 'fur coat', 'handkerchief',
        'lab coat', 'maillot', 'military uniform', 'miniskirt', 'mitten',
        'overskirt', 'pajama', 'poncho', 'prayer rug', 'quilt', 'sarong',
        'shower cap', 'ski mask', 'sleeping bag', 'sock', 'stole', 'suit',
        'swimming trunks', 'velvet', 'wool', 'bath towel', 'dishrag',
        'doormat', 'theater curtain', 'backpack', 'purse', 'mailbag',
        'wallet', 'running shoe', 'sandal', 'loafer', 'cowboy boot', 'clog'
    ],
}

_KEYWORD_RULES = sorted(
    [
        (len(kw), cat, kw.lower().replace('_', ' '), re.compile(r'(?<!\w)' + re.escape(kw.lower().replace('_', ' ')) + r'(?!\w)'))
        for cat, kws in IMAGENET_TO_WASTE.items()
        for kw in kws
    ],
    key=lambda x: -x[0]
)
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def extract_visual_features(rgb_224):
    """Extract 64-dim color (HSV/LAB) and texture (gradient/Laplacian) features."""
    u8 = rgb_224 if rgb_224.dtype == np.uint8 else np.clip(rgb_224 * 255.0, 0, 255).astype(np.uint8)
    hsv = cv2.cvtColor(u8, cv2.COLOR_RGB2HSV)
    h_hist = cv2.calcHist([hsv], [0], None, [18], [0, 180]).flatten()
    s_hist = cv2.calcHist([hsv], [1], None, [16], [0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [16], [0, 256]).flatten()
    h_hist /= h_hist.sum() + 1e-6
    s_hist /= s_hist.sum() + 1e-6
    v_hist /= v_hist.sum() + 1e-6

    lab = cv2.cvtColor(u8, cv2.COLOR_RGB2LAB).astype(np.float32) / 255.0
    lab_stats = np.concatenate([lab.mean(axis=(0, 1)), lab.std(axis=(0, 1))])

    gray = cv2.cvtColor(u8, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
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
        float((hsv[:, :, 1] < 40).mean()),
        float((hsv[:, :, 2] > 200).mean()),
        float((hsv[:, :, 1] > 100).mean()),
    ], dtype=np.float32)

    return np.concatenate([h_hist, s_hist, v_hist, lab_stats, tex]).astype(np.float32)


class WasteClassifier:
    def __init__(self):
        self.session = None
        self.input_name = None
        self.labels = []
        self.head_model = None
        self.head_categories = CATEGORIES
        self.feat_mean = None
        self.feat_std = None

        base_dir = os.path.dirname(__file__)
        model_path = os.path.join(base_dir, 'models', 'mobilenetv2.onnx')
        label_path = os.path.join(base_dir, 'models', 'imagenet_classes.txt')
        head_path = os.path.join(base_dir, 'models', 'waste_head.pt')

        try:
            import onnxruntime as ort
            if os.path.exists(model_path) and os.path.exists(label_path):
                sess_opts = ort.SessionOptions()
                sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                sess_opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
                self.session = ort.InferenceSession(model_path, sess_options=sess_opts)
                self.input_name = self.session.get_inputs()[0].name
                with open(label_path, 'r') as f:
                    self.labels = [line.strip() for line in f.readlines()]
                print("Success: ONNX model and labels loaded.")
            else:
                print("Warning: ONNX model files not found. Running in simulation mode.")
        except ImportError:
            print("Warning: onnxruntime not found. Running in simulation mode.")

        if self.session is not None and os.path.exists(head_path):
            try:
                import torch
                import torch.nn as nn

                ckpt = torch.load(head_path, map_location='cpu', weights_only=False)

                class _WasteHeadMLP(nn.Module):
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

                head = _WasteHeadMLP(ckpt['in_dim'], len(ckpt['categories']))
                head.load_state_dict(ckpt['state_dict'])
                head.eval()
                self.head_model = head
                self.head_categories = ckpt['categories']
                self.feat_mean = ckpt['feat_mean']
                self.feat_std = ckpt['feat_std']
                print(f"Success: Trained 9-class head loaded (val_acc={ckpt.get('val_accuracy', 0)*100:.2f}%).")
            except Exception as e:
                print(f"Warning: Could not load trained waste_head.pt ({e}). Using semantic mapping only.")

    def _map_imagenet_to_waste(self, class_name):
        """Map an ImageNet class name to one of the 9 waste categories."""
        class_lower = class_name.lower().replace('_', ' ').strip()

        for _, category, kw, _ in _KEYWORD_RULES:
            if class_lower == kw:
                return category

        for _, category, _, pattern in _KEYWORD_RULES:
            if pattern.search(class_lower):
                return category

        if any(w in class_lower for w in ['plastic', 'poly', 'vial']):
            return 'Plastic'
        if any(w in class_lower for w in ['cardboard', 'carton']):
            return 'Cardboard'
        if any(w in class_lower for w in ['paper', 'envelope', 'newspaper']):
            return 'Paper'
        if any(w in class_lower for w in ['metal', 'steel', 'iron', 'aluminum', 'brass', 'copper', 'alloy', 'foil']):
            return 'Metal'
        if any(w in class_lower for w in ['glass', 'crystal']):
            return 'Glass'
        if any(w in class_lower for w in ['wood', 'timber', 'lumber']):
            return 'Wood'
        if any(w in class_lower for w in ['food', 'fruit', 'vegetable', 'organic', 'compost']):
            return 'Organic'
        if any(w in class_lower for w in ['computer', 'electronic', 'phone', 'camera', 'keyboard']):
            return 'E-Waste'
        if any(w in class_lower for w in ['cloth', 'fabric', 'textile', 'shirt', 'coat', 'shoe']):
            return 'Textile'

        return None

    def _run_onnx_logits_and_probs(self, rgb_224):
        """Run MobileNetV2 ONNX on a single (224, 224, 3) RGB image."""
        img = rgb_224.astype(np.float32)
        if np.max(img) > 1.0:
            img = img / 255.0
        img = (img - _IMAGENET_MEAN) / _IMAGENET_STD
        img = np.transpose(img, (2, 0, 1))[None, ...]
        logits = self.session.run(None, {self.input_name: img})[0][0].astype(np.float32)
        exp_l = np.exp(logits - np.max(logits))
        probs = (exp_l / np.sum(exp_l)).astype(np.float32)
        return logits, probs

    def _build_crops(self, image_input):
        """Build multi-crop ensemble from either a full-res RGB image or a 224x224 tensor."""
        arr = image_input[0] if len(image_input.shape) == 4 else image_input
        h, w = arr.shape[:2]

        if (h, w) == (224, 224):
            return [arr, cv2.flip(arr, 1)]

        scale = 256.0 / min(h, w)
        nh = max(224, int(round(h * scale)))
        nw = max(224, int(round(w * scale)))
        interp = cv2.INTER_AREA if min(h, w) > 256 else cv2.INTER_LINEAR
        r256 = cv2.resize(arr, (nw, nh), interpolation=interp)
        y0, x0 = (nh - 224) // 2, (nw - 224) // 2
        center_crop = r256[y0:y0 + 224, x0:x0 + 224]
        full_crop = cv2.resize(arr, (224, 224), interpolation=cv2.INTER_AREA if min(h, w) > 224 else cv2.INTER_LINEAR)

        crops = [center_crop, full_crop]
        return crops

    def check_image_clarity(self, rgb_img):
        """Check for blank/obstructed or severely blurry images."""
        arr = rgb_img[0] if len(rgb_img.shape) == 4 else rgb_img
        u8 = arr if arr.dtype == np.uint8 else np.clip(arr * 255.0, 0, 255).astype(np.uint8)
        h, w = u8.shape[:2]
        if max(h, w) > 512:
            scale = 512.0 / max(h, w)
            u8 = cv2.resize(u8, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(u8, cv2.COLOR_RGB2GRAY)
        contrast_std = float(gray.std())
        if contrast_std < 10.0:
            return False, "Image appears blank, too dark, or obstructed. Please capture a clear live photo."
        lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if lap_var < 25.0:
            return False, "Image is too blurry. Please hold the camera steady and retake."
        return True, None

    def inspect_for_alert(self, rgb_img, require_waste=True):
        """Validate clarity and verify waste presence for civic alert uploads."""
        ok, err = self.check_image_clarity(rgb_img)
        if not ok:
            return {'accepted': False, 'reason': err}

        result = self.predict(rgb_img, include_diagnostics=True)
        if not require_waste:
            return {'accepted': True, 'prediction': result}

        diag = result.pop('_diag', {})
        top1_idx = diag.get('top1_idx', -1)
        top1_prob = diag.get('top1_prob', 0.0)
        total_mapped = diag.get('total_mapped', 0.0)
        mlp_max = diag.get('mlp_max', 1.0)
        top1_label = diag.get('top1_label', '')

        # Reject obvious non-waste (pets/animals 0..397 or pure landscapes 970..980) when waste signal is absent
        is_animal_or_scenery = (0 <= top1_idx <= 397) or (970 <= top1_idx <= 980)
        if is_animal_or_scenery and top1_prob >= 0.35 and total_mapped < 0.08:
            return {
                'accepted': False,
                'reason': f"Non-waste image detected ({top1_label}). Please capture actual road or public waste."
            }

        if mlp_max < 0.32 and total_mapped < 0.05:
            return {
                'accepted': False,
                'reason': "Could not detect waste in this photo. Move closer and capture the waste pile clearly."
            }

        return {'accepted': True, 'prediction': result}

    def predict(self, preprocessed_image, include_diagnostics=False):
        """Predict the waste category using the trained 9-class head + ImageNet semantic prior."""
        if self.session is None:
            class_idx = np.random.randint(0, len(CATEGORIES))
            confidence = np.random.uniform(0.70, 0.95)
            cat = CATEGORIES[class_idx]
            return {
                'category': cat,
                'confidence': f"{confidence * 100:.2f}%",
                'instructions': INSTRUCTIONS[cat],
                'demo_mode': True
            }

        crops = self._build_crops(preprocessed_image)
        probs_sum = np.zeros(len(self.labels), dtype=np.float64)
        feats_list = []

        for crop in crops:
            logits, probs = self._run_onnx_logits_and_probs(crop)
            probs_sum += probs
            if self.head_model is not None:
                vis = extract_visual_features(crop)
                feats_list.append(np.concatenate([logits, probs * 10.0, vis]).astype(np.float32))

        imagenet_probs = probs_sum / len(crops)
        sorted_indices = np.argsort(imagenet_probs)[::-1]

        # Compute ImageNet semantic category distribution
        semantic_scores = {c: 0.0 for c in self.head_categories}
        total_mapped = 0.0
        for rank, idx in enumerate(sorted_indices):
            if rank >= 15 and total_mapped > 0.0:
                break
            cat = self._map_imagenet_to_waste(self.labels[idx])
            if cat and cat in semantic_scores:
                score = float(imagenet_probs[idx])
                semantic_scores[cat] += score
                total_mapped += score

        semantic_dist = np.zeros(len(self.head_categories), dtype=np.float64)
        if total_mapped > 0.0:
            for i, cat in enumerate(self.head_categories):
                semantic_dist[i] = semantic_scores[cat] / total_mapped

        mlp_max = 1.0
        if self.head_model is not None:
            import torch
            feats = (np.stack(feats_list) - self.feat_mean) / self.feat_std
            with torch.no_grad():
                mlp_probs = torch.softmax(self.head_model(torch.from_numpy(feats)), dim=1).mean(dim=0).numpy()
            mlp_max = float(np.max(mlp_probs))

            # Blend trained 9-class head (0.82) with semantic ImageNet prior (0.18) when mapped
            if total_mapped > 0.0:
                final_probs = 0.82 * mlp_probs + 0.18 * semantic_dist
            else:
                final_probs = mlp_probs

            best_idx = int(np.argmax(final_probs))
            best_category = self.head_categories[best_idx]
            raw_conf = float(final_probs[best_idx])
            best_confidence = min(0.99, max(0.55, 0.45 + 0.54 * raw_conf))
        else:
            if total_mapped > 0.0:
                best_idx = int(np.argmax(semantic_dist))
                best_category = self.head_categories[best_idx]
                best_confidence = 0.68 + 0.30 * float(semantic_dist[best_idx])
            else:
                best_category = 'Plastic'
                best_confidence = 0.50 + 0.45 * float(imagenet_probs[sorted_indices[0]])

        best_label = self.labels[sorted_indices[0]]
        for idx in sorted_indices[:30]:
            if self._map_imagenet_to_waste(self.labels[idx]) == best_category:
                best_label = self.labels[idx]
                break

        print(f"ONNX prediction: {best_label} -> {best_category} (confidence: {best_confidence*100:.2f}%)")

        out = {
            'category': best_category,
            'confidence': f"{best_confidence * 100:.2f}%",
            'instructions': INSTRUCTIONS[best_category],
            'demo_mode': False
        }
        if include_diagnostics:
            top1_idx = int(sorted_indices[0])
            out['_diag'] = {
                'top1_idx': top1_idx,
                'top1_prob': float(imagenet_probs[top1_idx]),
                'top1_label': self.labels[top1_idx],
                'total_mapped': float(total_mapped),
                'mlp_max': mlp_max,
            }
        return out


# Global instance for use in Flask app
_classifier = None


def get_classifier():
    global _classifier
    if _classifier is None:
        _classifier = WasteClassifier()
    return _classifier
