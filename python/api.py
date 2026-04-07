import base64
import datetime
import json
import math
import os
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

try:
    import mysql.connector
except Exception:
    mysql = None

MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1").strip()
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306").strip())
MYSQL_USER = os.getenv("MYSQL_USER", "root").strip()
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "hiusa_backend").strip()
MYSQL_STUDENT_TABLE = "students"

MAX_PROTOTYPES_PER_STUDENT = 12
DEFAULT_THRESHOLD = 0.72
DEFAULT_MARGIN = 0.035
BATCH_THRESHOLD = 0.80
BATCH_MARGIN = 0.05
BATCH_MIN_VOTE_RATIO = 0.70
BATCH_MIN_WIN_VOTES = 5

app = FastAPI(title="Hiusa Face Attendance API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_mysql_connection(with_database: bool = True):
    if mysql is None:
        raise RuntimeError("mysql-connector-python is not installed.")

    base_kwargs = {
        "host": MYSQL_HOST,
        "port": MYSQL_PORT,
        "user": MYSQL_USER,
        "password": MYSQL_PASSWORD,
    }

    try:
        if with_database:
            return mysql.connector.connect(database=MYSQL_DATABASE, **base_kwargs)
        return mysql.connector.connect(**base_kwargs)
    except Exception as exc:
        if with_database and "Unknown database" in str(exc):
            bootstrap = mysql.connector.connect(**base_kwargs)
            cursor = bootstrap.cursor()
            cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DATABASE}`")
            cursor.close()
            bootstrap.close()
            return mysql.connector.connect(database=MYSQL_DATABASE, **base_kwargs)
        raise


def ensure_mysql_tables() -> None:
    """Add face columns to the students table if they don't exist yet."""
    conn = get_mysql_connection()
    cursor = conn.cursor()

    for col, definition in [
        ("embeddings_json", "LONGTEXT NULL"),
        ("embedding_count", "SMALLINT UNSIGNED NOT NULL DEFAULT 0"),
    ]:
        cursor.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
            (MYSQL_DATABASE, MYSQL_STUDENT_TABLE, col),
        )
        if not cursor.fetchone():
            cursor.execute(
                f"ALTER TABLE {MYSQL_STUDENT_TABLE} ADD COLUMN {col} {definition}"
            )
            conn.commit()

    cursor.close()
    conn.close()


@app.on_event("startup")
def startup() -> None:
    ensure_mysql_tables()


CASCADE_PATHS = [
    os.path.join(os.path.dirname(__file__), "haarcascade_frontalface_default.xml"),
    os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"),
]


_face_detector = None
for _path in CASCADE_PATHS:
    if os.path.isfile(_path):
        detector = cv2.CascadeClassifier(_path)
        if not detector.empty():
            _face_detector = detector
            break

if _face_detector is None:
    raise RuntimeError("Could not load haarcascade_frontalface_default.xml")


_hog = cv2.HOGDescriptor((64, 64), (16, 16), (8, 8), (8, 8), 9)


def l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = np.linalg.norm(arr)
    return arr if norm == 0 else arr / norm


def lbp_histogram(gray: np.ndarray) -> np.ndarray:
    center = gray[1:-1, 1:-1]
    lbp = np.zeros_like(center, dtype=np.uint8)

    neighbors = [
        gray[:-2, :-2],
        gray[:-2, 1:-1],
        gray[:-2, 2:],
        gray[1:-1, 2:],
        gray[2:, 2:],
        gray[2:, 1:-1],
        gray[2:, :-2],
        gray[1:-1, :-2],
    ]

    for bit, neighbor in enumerate(neighbors):
        lbp |= ((neighbor >= center).astype(np.uint8) << bit)

    hist, _ = np.histogram(lbp.ravel(), bins=32, range=(0, 256), density=True)
    return hist.astype(np.float32)


def preprocess_face(face_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(face_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (96, 96))
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    return gray


def face_quality_score(gray: np.ndarray) -> float:
    sharpness = cv2.Laplacian(gray, cv2.CV_64F).var()
    contrast = float(np.std(gray))
    brightness = float(np.mean(gray))

    brightness_penalty = 1.0
    if brightness < 40 or brightness > 220:
        brightness_penalty = 0.6

    return float((sharpness * 0.7 + contrast * 1.2) * brightness_penalty)


def compute_face_embedding(face_bgr: np.ndarray) -> tuple[np.ndarray | None, float]:
    gray = preprocess_face(face_bgr)
    quality = face_quality_score(gray)

    hog_input = cv2.resize(gray, (64, 64))
    hog_vec = _hog.compute(hog_input)
    if hog_vec is None:
        return None, quality

    lbp_vec = lbp_histogram(gray)
    combined = np.concatenate([hog_vec.flatten(), lbp_vec], axis=0)

    return l2_normalize(combined), quality


def cosine_similarity(v1: np.ndarray, v2: np.ndarray) -> float:
    a = l2_normalize(v1)
    b = l2_normalize(v2)

    if a.size == 0 or b.size == 0 or a.shape != b.shape:
        return -1.0

    return float(np.dot(a, b))


def decode_image_b64(b64_string: str) -> np.ndarray:
    payload = b64_string.split(",", 1)[1] if "," in b64_string else b64_string
    data = base64.b64decode(payload)
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)

    if img is None:
        raise ValueError("Could not decode image data.")

    return img


def detect_largest_face(img_bgr: np.ndarray) -> np.ndarray | None:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    faces = _face_detector.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(50, 50),
    )

    if len(faces) == 0:
        return None

    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    margin = int(min(w, h) * 0.18)

    x1 = max(x - margin, 0)
    y1 = max(y - margin, 0)
    x2 = min(x + w + margin, img_bgr.shape[1])
    y2 = min(y + h + margin, img_bgr.shape[0])

    return img_bgr[y1:y2, x1:x2]


def clean_enrollment_embeddings(embeddings: list[np.ndarray]) -> list[np.ndarray]:
    if not embeddings:
        return []

    stacked = np.vstack(embeddings)
    center = l2_normalize(np.mean(stacked, axis=0))

    scored = []
    for emb in embeddings:
        score = cosine_similarity(emb, center)
        scored.append((score, emb))

    scored.sort(key=lambda item: item[0], reverse=True)
    selected = [item[1] for item in scored[:MAX_PROTOTYPES_PER_STUDENT]]

    return [l2_normalize(item) for item in selected]


def serialize_embeddings(embeddings: list[np.ndarray]) -> str:
    payload = [[float(x) for x in emb] for emb in embeddings]
    return json.dumps(payload)


def deserialize_embeddings(raw_json: str) -> list[np.ndarray]:
    try:
        raw = json.loads(raw_json)
    except Exception:
        return []

    if not isinstance(raw, list):
        return []

    decoded = []
    for item in raw:
        try:
            vec = np.array(item, dtype=np.float32)
            if vec.size > 0:
                decoded.append(l2_normalize(vec))
        except Exception:
            continue

    return decoded


def upsert_student_embeddings(student_id: str, embeddings: list[np.ndarray]) -> None:
    """Update face embedding columns on the existing students row (created by Laravel)."""
    conn = get_mysql_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            f"UPDATE {MYSQL_STUDENT_TABLE} "
            "SET embeddings_json = %s, embedding_count = %s, has_face_data = 1, updated_at = NOW() "
            "WHERE student_id = %s",
            (serialize_embeddings(embeddings), len(embeddings), student_id),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"Student '{student_id}' not found in database.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
        conn.close()


def load_registered_students() -> list[dict[str, Any]]:
    conn = get_mysql_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        f"SELECT student_id, student_name, embeddings_json, embedding_count, updated_at "
        f"FROM {MYSQL_STUDENT_TABLE} "
        f"WHERE has_face_data = 1 AND embeddings_json IS NOT NULL AND embeddings_json != ''"
    )
    rows = cursor.fetchall() or []
    cursor.close()
    conn.close()

    result: list[dict[str, Any]] = []
    for row in rows:
        embeddings = deserialize_embeddings(row.get("embeddings_json", "[]"))
        if not embeddings:
            continue

        result.append(
            {
                "student_id": str(row["student_id"]),
                "student_name": str(row["student_name"]),
                "embeddings": embeddings,
                "embedding_count": int(row.get("embedding_count") or len(embeddings)),
                "updated_at": row.get("updated_at"),
            }
        )

    return result


class EnrollBatch(BaseModel):
    student_id: str
    student_name: str
    frames: list[str]


class RecognizeFrame(BaseModel):
    image_b64: str
    match_threshold: float = DEFAULT_THRESHOLD


@app.get("/")
def root() -> dict[str, str]:
    return {"status": "ok", "service": "Hiusa Face Attendance API", "docs": "/docs"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/enroll/commit")
def enroll_commit(body: EnrollBatch):
    if not body.frames:
        raise HTTPException(status_code=422, detail="No frames provided.")

    collected_embeddings: list[np.ndarray] = []
    qualities: list[float] = []
    face_detected_count = 0
    low_quality_count = 0
    embedding_failed_count = 0

    for frame in body.frames:
        try:
            img = decode_image_b64(frame)
            face = detect_largest_face(img)
            if face is None:
                continue
            face_detected_count += 1

            embedding, quality = compute_face_embedding(face)
            if embedding is None:
                embedding_failed_count += 1
                continue

            if quality < 30:
                low_quality_count += 1
                continue

            collected_embeddings.append(embedding)
            qualities.append(quality)
        except Exception:
            continue

    if len(collected_embeddings) < 5:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Need at least 5 clear face frames. Try better lighting and keep your face centered.",
                "frames_received": len(body.frames),
                "faces_detected": face_detected_count,
                "usable_frames": len(collected_embeddings),
                "low_quality_frames": low_quality_count,
                "embedding_failed_frames": embedding_failed_count,
            },
        )

    cleaned = clean_enrollment_embeddings(collected_embeddings)
    try:
        upsert_student_embeddings(body.student_id, cleaned)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Database save failed: {exc}",
        ) from exc

    return {
        "status": "enrolled",
        "student_id": body.student_id,
        "student_name": body.student_name,
        "frames_received": len(body.frames),
        "frames_used": len(collected_embeddings),
        "prototypes_saved": len(cleaned),
        "avg_quality": round(float(np.mean(qualities)), 2) if qualities else 0.0,
    }


@app.post("/recognize")
def recognize(body: RecognizeFrame):
    registered = load_registered_students()
    if not registered:
        raise HTTPException(status_code=404, detail="No registered face data found.")

    img = decode_image_b64(body.image_b64)
    face = detect_largest_face(img)
    if face is None:
        return {
            "recognized": False,
            "student_id": None,
            "student_name": "Unknown",
            "score": 0.0,
            "reason": "no_face_detected",
        }

    probe, quality = compute_face_embedding(face)
    if probe is None:
        return {
            "recognized": False,
            "student_id": None,
            "student_name": "Unknown",
            "score": 0.0,
            "reason": "embedding_failed",
        }

    if quality < 40:
        return {
            "recognized": False,
            "student_id": None,
            "student_name": "Unknown",
            "score": 0.0,
            "reason": "low_face_quality",
            "quality": round(quality, 2),
        }

    student_scores = []
    for reg in registered:
        candidate_scores = [cosine_similarity(probe, emb) for emb in reg["embeddings"]]
        if not candidate_scores:
            continue

        max_score = float(np.max(candidate_scores))
        mean_top = float(np.mean(sorted(candidate_scores, reverse=True)[:3]))
        combined_score = (max_score * 0.7) + (mean_top * 0.3)

        student_scores.append(
            {
                "student_id": reg["student_id"],
                "student_name": reg["student_name"],
                "score": combined_score,
            }
        )

    if not student_scores:
        return {
            "recognized": False,
            "student_id": None,
            "student_name": "Unknown",
            "score": 0.0,
            "reason": "no_candidates",
        }

    student_scores.sort(key=lambda item: item["score"], reverse=True)
    best = student_scores[0]
    second_score = student_scores[1]["score"] if len(student_scores) > 1 else -1.0
    margin = float(best["score"] - second_score)

    threshold = float(body.match_threshold)
    if best["score"] < threshold or margin < DEFAULT_MARGIN:
        return {
            "recognized": False,
            "student_id": None,
            "student_name": "Unknown",
            "score": round(float(best["score"]), 4),
            "reason": "below_threshold_or_ambiguous",
            "margin": round(margin, 4),
        }

    recognized_at = datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    return {
        "recognized": True,
        "student_id": best["student_id"],
        "student_name": best["student_name"],
        "score": round(float(best["score"]), 4),
        "margin": round(margin, 4),
        "quality": round(quality, 2),
        "recognized_at": recognized_at,
    }


class RecognizeBatch(BaseModel):
    frames: list[str]
    match_threshold: float = BATCH_THRESHOLD


@app.post("/recognize-batch")
def recognize_batch(body: RecognizeBatch):
    """
    Run recognition on multiple frames and return the majority-vote winner.
    A student must win more than half the valid frames to be confirmed.
    """
    registered = load_registered_students()
    if not registered:
        raise HTTPException(status_code=404, detail="No registered face data found.")

    vote_scores: dict[str, list[float]] = {}  # student_id -> list of per-frame scores
    best_student_meta: dict[str, dict] = {}   # student_id -> {student_name}
    valid_frames = 0

    for frame_b64 in body.frames:
        try:
            img = decode_image_b64(frame_b64)
        except Exception:
            continue

        face = detect_largest_face(img)
        if face is None:
            continue

        probe, quality = compute_face_embedding(face)
        if probe is None or quality < 45:
            continue

        valid_frames += 1

        student_scores = []
        for reg in registered:
            candidate_scores = [cosine_similarity(probe, emb) for emb in reg["embeddings"]]
            if not candidate_scores:
                continue
            max_score = float(np.max(candidate_scores))
            mean_top = float(np.mean(sorted(candidate_scores, reverse=True)[:3]))
            combined = (max_score * 0.7) + (mean_top * 0.3)
            student_scores.append({"student_id": reg["student_id"], "student_name": reg["student_name"], "score": combined})

        if not student_scores:
            continue

        student_scores.sort(key=lambda x: x["score"], reverse=True)
        best = student_scores[0]
        second = student_scores[1]["score"] if len(student_scores) > 1 else -1.0
        margin = best["score"] - second

        if best["score"] >= float(body.match_threshold) and margin >= BATCH_MARGIN:
            sid = best["student_id"]
            vote_scores.setdefault(sid, []).append(best["score"])
            best_student_meta[sid] = {"student_name": best["student_name"]}

    if valid_frames == 0:
        return {"recognized": False, "reason": "no_valid_frames", "valid_frames": 0}

    if not vote_scores:
        return {"recognized": False, "reason": "no_confident_match", "valid_frames": valid_frames}

    # pick winner by vote count, break ties by mean score
    winner_id = max(vote_scores, key=lambda sid: (len(vote_scores[sid]), float(np.mean(vote_scores[sid]))))
    winner_votes = len(vote_scores[winner_id])
    winner_mean = float(np.mean(vote_scores[winner_id]))

    required_votes = max(BATCH_MIN_WIN_VOTES, int(math.ceil(valid_frames * BATCH_MIN_VOTE_RATIO)))
    if winner_votes < required_votes:
        return {
            "recognized": False,
            "reason": "insufficient_consensus",
            "valid_frames": valid_frames,
            "best_candidate": winner_id,
            "votes": winner_votes,
            "required_votes": required_votes,
        }

    recognized_at = datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    return {
        "recognized": True,
        "student_id": winner_id,
        "student_name": best_student_meta[winner_id]["student_name"],
        "score": round(winner_mean, 4),
        "votes": winner_votes,
        "valid_frames": valid_frames,
        "vote_ratio": round(winner_votes / valid_frames, 2),
        "recognized_at": recognized_at,
    }


class DetectFrame(BaseModel):
    image_b64: str


@app.post("/detect")
def detect(body: DetectFrame):
    """Lightweight face presence check used by the live camera indicator."""
    try:
        img = decode_image_b64(body.image_b64)
    except Exception:
        return {"face_detected": False, "hint": "Cannot read frame."}

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = _face_detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40))

    if len(faces) == 0:
        return {"face_detected": False, "hint": "No face detected. Position your face in the camera."}

    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    fh, fw = img.shape[:2]

    face_cx = x + w / 2
    face_cy = y + h / 2
    frame_cx = fw / 2
    frame_cy = fh / 2

    offset_x = (face_cx - frame_cx) / frame_cx
    offset_y = (face_cy - frame_cy) / frame_cy
    face_area_ratio = (w * h) / (fw * fh)

    if face_area_ratio < 0.04:
        hint = "Move closer to the camera."
    elif face_area_ratio > 0.45:
        hint = "Move back a little."
    elif offset_x < -0.25:
        hint = "Move slightly to the right."
    elif offset_x > 0.25:
        hint = "Move slightly to the left."
    elif offset_y < -0.25:
        hint = "Tilt your head down slightly."
    elif offset_y > 0.25:
        hint = "Tilt your head up slightly."
    else:
        hint = "Hold still — face centered."

    return {"face_detected": True, "hint": hint}
