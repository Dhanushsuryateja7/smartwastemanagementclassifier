import cv2
import numpy as np


def _resize_and_center_crop(img_rgb, target_size=(224, 224)):
    """Resize preserving aspect ratio (shortest side -> 256) and center crop."""
    h, w = img_rgb.shape[:2]
    target_h, target_w = target_size
    scale = 256.0 / min(h, w)
    nh = max(target_h, int(round(h * scale)))
    nw = max(target_w, int(round(w * scale)))
    interp = cv2.INTER_AREA if min(h, w) > 256 else cv2.INTER_LINEAR
    resized = cv2.resize(img_rgb, (nw, nh), interpolation=interp)
    y0 = (nh - target_h) // 2
    x0 = (nw - target_w) // 2
    return resized[y0:y0 + target_h, x0:x0 + target_w]


def decode_image_from_buffer(buffer):
    """Decode binary image buffer to full-resolution RGB uint8 array."""
    try:
        nparr = np.frombuffer(buffer, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Could not decode image from buffer")
        return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    except Exception as e:
        print(f"Error decoding image buffer: {e}")
        return None


def preprocess_image(image_path, target_size=(224, 224)):
    """
    Preprocess the image for CNN model.
    """
    try:
        img = cv2.imread(image_path)
        if img is None:
            raise ValueError(f"Could not read image from {image_path}")

        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        img = _resize_and_center_crop(img, target_size)
        img = img.astype(np.float32) / 255.0
        img = np.expand_dims(img, axis=0)
        return img
    except Exception as e:
        print(f"Error in preprocessing: {e}")
        return None


def preprocess_from_buffer(buffer, target_size=(224, 224)):
    """
    Preprocess image from binary buffer (e.g., from Flask request).
    """
    try:
        img = decode_image_from_buffer(buffer)
        if img is None:
            return None

        img = _resize_and_center_crop(img, target_size)
        img = img.astype(np.float32) / 255.0
        img = np.expand_dims(img, axis=0)
        return img
    except Exception as e:
        print(f"Error in buffer preprocessing: {e}")
        return None
