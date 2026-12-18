import os
import math
import uuid
import base64
import hashlib
import secrets
import datetime
import random
import threading
import cv2
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from preprocessing import decode_image_from_buffer
from model_utils import get_classifier, CATEGORIES
from webauthn_utils import b64url_encode, verify_registration_response, verify_assertion_response

app = Flask(__name__)
app.config['SECRET_KEY'] = 'ecosort_secret_key_99'
if os.environ.get('VERCEL'):
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:////tmp/database.db'
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

def _utc_now():
    """Return naive UTC datetime compatible with existing SQLite DateTime rows."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

# -- Database Models --
VALID_ROLES = ('citizen', 'municipal')

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    employee_id = db.Column(db.String(64), unique=True, nullable=True)
    password = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(30), nullable=False, default='citizen')
    trust_score = db.Column(db.Integer, nullable=False, default=100)
    is_blocked = db.Column(db.Boolean, nullable=False, default=False)
    blocked_reason = db.Column(db.String(200), nullable=True)
    bound_device_id = db.Column(db.String(255), nullable=True)


class BiometricCredential(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    credential_id = db.Column(db.String(255), unique=True, nullable=False)
    public_key_pem = db.Column(db.Text, nullable=False)
    sign_count = db.Column(db.Integer, nullable=False, default=0)
    device_label = db.Column(db.String(120), default="Registered Device")
    device_token_hash = db.Column(db.String(128), nullable=False)
    created_at = db.Column(db.DateTime, default=_utc_now)
    last_used_at = db.Column(db.DateTime, nullable=True)


class AuthChallenge(db.Model):
    challenge = db.Column(db.String(128), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    purpose = db.Column(db.String(30), nullable=False, default='login')
    rp_id = db.Column(db.String(120), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, nullable=False, default=False)

class Scan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    material = db.Column(db.String(50), nullable=False)
    confidence = db.Column(db.String(10), nullable=False)
    timestamp = db.Column(db.DateTime, default=_utc_now)
    location = db.Column(db.String(50), default="Main Entrance")

class MunicipalAlert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reporter_name = db.Column(db.String(80), nullable=False)
    material = db.Column(db.String(50), nullable=False)
    confidence = db.Column(db.String(10), nullable=False)
    location = db.Column(db.String(150), nullable=False)
    description = db.Column(db.String(300), default="")
    image_url = db.Column(db.String(255), nullable=False)
    after_image_url = db.Column(db.String(255), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    accuracy_m = db.Column(db.Float, nullable=True)
    completed_lat = db.Column(db.Float, nullable=True)
    completed_lng = db.Column(db.Float, nullable=True)
    completion_distance_m = db.Column(db.Float, nullable=True)
    report_count = db.Column(db.Integer, nullable=False, default=1)
    priority_score = db.Column(db.Integer, nullable=False, default=10)
    priority_level = db.Column(db.String(20), nullable=False, default='LOW')
    is_critical_zone = db.Column(db.Boolean, nullable=False, default=False)
    sla_due_at = db.Column(db.DateTime, nullable=True)
    is_escalated = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(30), nullable=False, default='Pending')
    created_at = db.Column(db.DateTime, default=_utc_now)
    completed_at = db.Column(db.DateTime, nullable=True)
    completed_by = db.Column(db.String(80), nullable=True)


class AlertReport(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    alert_id = db.Column(db.Integer, db.ForeignKey('municipal_alert.id'), nullable=False)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reporter_name = db.Column(db.String(80), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    image_url = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=_utc_now)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    alert_id = db.Column(db.Integer, db.ForeignKey('municipal_alert.id'), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.String(300), nullable=False)
    before_image_url = db.Column(db.String(255), nullable=True)
    after_image_url = db.Column(db.String(255), nullable=True)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=_utc_now)


class CameraChallenge(db.Model):
    nonce = db.Column(db.String(64), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    purpose = db.Column(db.String(30), nullable=False, default='report')
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, nullable=False, default=False)


# Initialize database
with app.app_context():
    # Ensure legacy SQLite databases get new columns safely
    inspector = db.inspect(db.engine)
    existing_tables = inspector.get_table_names()
    if 'user' in existing_tables:
        cols = {c['name'] for c in inspector.get_columns('user')}
        user_migrations = [
            ('role', "ALTER TABLE user ADD COLUMN role VARCHAR(30) NOT NULL DEFAULT 'citizen'"),
            ('employee_id', "ALTER TABLE user ADD COLUMN employee_id VARCHAR(64)"),
            ('trust_score', "ALTER TABLE user ADD COLUMN trust_score INTEGER NOT NULL DEFAULT 100"),
            ('is_blocked', "ALTER TABLE user ADD COLUMN is_blocked BOOLEAN NOT NULL DEFAULT 0"),
            ('blocked_reason', "ALTER TABLE user ADD COLUMN blocked_reason VARCHAR(200)"),
            ('bound_device_id', "ALTER TABLE user ADD COLUMN bound_device_id VARCHAR(255)"),
        ]
        for col_name, ddl in user_migrations:
            if col_name not in cols:
                db.session.execute(db.text(ddl))
        db.session.commit()

    if 'municipal_alert' in existing_tables:
        alert_cols = {c['name'] for c in inspector.get_columns('municipal_alert')}
        migrations = [
            ('after_image_url', "ALTER TABLE municipal_alert ADD COLUMN after_image_url VARCHAR(255)"),
            ('latitude', "ALTER TABLE municipal_alert ADD COLUMN latitude FLOAT"),
            ('longitude', "ALTER TABLE municipal_alert ADD COLUMN longitude FLOAT"),
            ('accuracy_m', "ALTER TABLE municipal_alert ADD COLUMN accuracy_m FLOAT"),
            ('completed_lat', "ALTER TABLE municipal_alert ADD COLUMN completed_lat FLOAT"),
            ('completed_lng', "ALTER TABLE municipal_alert ADD COLUMN completed_lng FLOAT"),
            ('completion_distance_m', "ALTER TABLE municipal_alert ADD COLUMN completion_distance_m FLOAT"),
            ('report_count', "ALTER TABLE municipal_alert ADD COLUMN report_count INTEGER NOT NULL DEFAULT 1"),
            ('priority_score', "ALTER TABLE municipal_alert ADD COLUMN priority_score INTEGER NOT NULL DEFAULT 10"),
            ('priority_level', "ALTER TABLE municipal_alert ADD COLUMN priority_level VARCHAR(20) NOT NULL DEFAULT 'LOW'"),
            ('is_critical_zone', "ALTER TABLE municipal_alert ADD COLUMN is_critical_zone BOOLEAN NOT NULL DEFAULT 0"),
            ('sla_due_at', "ALTER TABLE municipal_alert ADD COLUMN sla_due_at DATETIME"),
            ('is_escalated', "ALTER TABLE municipal_alert ADD COLUMN is_escalated BOOLEAN NOT NULL DEFAULT 0"),
        ]
        for col_name, ddl in migrations:
            if col_name not in alert_cols:
                db.session.execute(db.text(ddl))
        db.session.commit()

    db.create_all()
    if not User.query.filter_by(username='admin').first():
        hashed_pw = generate_password_hash('password', method='pbkdf2:sha256')
        admin_user = User(username='admin', password=hashed_pw, role='citizen')
        db.session.add(admin_user)
        db.session.commit()

        # Seed 15 realistic historical scans for the admin demo user
        categories = CATEGORIES
        locations = ['Smart Bin #1', 'Smart Bin #2', 'Reception', 'Cafeteria', 'Lab Entrance']
        confidences = ['84.21%', '91.03%', '78.55%', '88.67%', '95.12%', '72.44%', '83.90%', '96.30%', '79.18%']
        now = _utc_now()
        for i in range(15):
            days_ago = random.randint(0, 6)
            hours_ago = random.randint(0, 23)
            ts = now - datetime.timedelta(days=days_ago, hours=hours_ago)
            scan = Scan(
                user_id=admin_user.id,
                material=random.choice(categories),
                confidence=random.choice(confidences),
                timestamp=ts,
                location=random.choice(locations)
            )
            db.session.add(scan)
        db.session.commit()

    muni_user = User.query.filter_by(username='municipal').first()
    if not muni_user:
        muni_pw = generate_password_hash('password', method='pbkdf2:sha256')
        muni_user = User(username='municipal', employee_id='EMP-1001', password=muni_pw, role='municipal')
        db.session.add(muni_user)
        db.session.commit()
    elif not muni_user.employee_id:
        muni_user.employee_id = 'EMP-1001'
        db.session.commit()

# Ensure upload directory exists
UPLOAD_FOLDER = '/tmp/uploads' if os.environ.get('VERCEL') else 'static/uploads'
if not os.path.exists(UPLOAD_FOLDER):
    try:
        os.makedirs(UPLOAD_FOLDER)
    except OSError:
        pass

@app.route('/')
def home():
    user_obj = db.session.get(User, session['user_id']) if session.get('user_id') else None
    if user_obj and user_obj.is_blocked:
        session.clear()
        user_obj = None
    return render_template(
        'index.html',
        user=user_obj.username if user_obj else None,
        role=user_obj.role if user_obj else 'citizen',
        trust_score=user_obj.trust_score if user_obj else 100,
        employee_id=user_obj.employee_id if user_obj else None,
        biometric_bound=bool(user_obj and user_obj.bound_device_id),
    )


def _hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _get_rp_id() -> str:
    return request.host.split(':')[0]


def _get_expected_origin() -> str:
    return f"{request.scheme}://{request.host}"


@app.route('/login', methods=['POST'])
def login():
    data = request.get_json(silent=True) or {}
    requested_role = data.get('role')
    identifier = (data.get('username') or '').strip()
    user = User.query.filter(
        db.or_(User.username == identifier, User.employee_id == identifier)
    ).first()
    if user and check_password_hash(user.password, data.get('password', '')):
        if user.is_blocked:
            return jsonify({
                "success": False,
                "message": user.blocked_reason or "Account blocked due to spam uploads."
            }), 403
        user_role = user.role or 'citizen'
        if requested_role in VALID_ROLES and user_role != requested_role:
            expected_label = 'Municipal Corporation' if user_role == 'municipal' else 'Normal Citizen'
            return jsonify({
                "success": False,
                "message": f"This account is registered under {expected_label}. Please switch account type."
            }), 403
        # If municipal worker already bound their account to a physical device, require matching device or biometric unlock
        client_cred_id = (data.get('credential_id') or '').strip()
        if user_role == 'municipal' and user.bound_device_id and client_cred_id != user.bound_device_id:
            return jsonify({
                "success": False,
                "message": "This Employee ID is bound to a registered worker phone. Use One-Tap Biometric Login on that device, or ask a Municipal Admin to reset device binding."
            }), 403

        device_token = secrets.token_urlsafe(32)
        session['user_id'] = user.id
        session['username'] = user.username
        session['role'] = user_role
        has_biometric = BiometricCredential.query.filter_by(user_id=user.id).first() is not None
        return jsonify({
            "success": True,
            "username": user.username,
            "employee_id": user.employee_id,
            "role": user_role,
            "trust_score": user.trust_score,
            "device_token": device_token,
            "biometric_enrolled": has_biometric,
        })
    return jsonify({"success": False, "message": "Invalid credentials"}), 401


@app.route('/register', methods=['POST'])
def register():
    data = request.get_json(silent=True) or {}
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    role = data.get('role', 'citizen')
    if role == 'municipal':
        return jsonify({
            "success": False,
            "message": "Municipal Corporation accounts cannot self-register. Contact a Municipal Admin for an official Employee ID."
        }), 403
    role = 'citizen'
    if not username or not password:
        return jsonify({"success": False, "message": "Username and password are required."}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"success": False, "message": "Username already exists."}), 409
    hashed_pw = generate_password_hash(password, method='pbkdf2:sha256')
    new_user = User(username=username, password=hashed_pw, role='citizen', trust_score=100)
    db.session.add(new_user)
    db.session.commit()
    device_token = secrets.token_urlsafe(32)
    session['user_id'] = new_user.id
    session['username'] = new_user.username
    session['role'] = new_user.role
    return jsonify({
        "success": True,
        "username": new_user.username,
        "role": new_user.role,
        "trust_score": new_user.trust_score,
        "device_token": device_token,
        "biometric_enrolled": False,
    })


@app.route('/api/auth/biometric/register-options', methods=['GET'])
def biometric_register_options():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Please sign in with your password first.'}), 401
    user = db.session.get(User, user_id)
    if not user or user.is_blocked:
        return jsonify({'error': 'Account unavailable.'}), 403

    rp_id = _get_rp_id()
    challenge_bytes = secrets.token_bytes(32)
    challenge_b64 = b64url_encode(challenge_bytes)
    db.session.add(AuthChallenge(
        challenge=challenge_b64,
        user_id=user.id,
        purpose='register',
        rp_id=rp_id,
        expires_at=_utc_now() + datetime.timedelta(seconds=180),
        used=False,
    ))
    db.session.commit()

    return jsonify({
        'challenge': challenge_b64,
        'rp': {'name': 'EcoSort AI Civic Portal', 'id': rp_id},
        'user': {
            'id': b64url_encode(f"user-{user.id}".encode('utf-8')),
            'name': user.employee_id or user.username,
            'displayName': f"{user.username} ({user.role})",
        },
        'pubKeyCredParams': [
            {'type': 'public-key', 'alg': -7},
            {'type': 'public-key', 'alg': -257},
        ],
        'authenticatorSelection': {
            'authenticatorAttachment': 'platform',
            'userVerification': 'preferred',
            'residentKey': 'preferred',
        },
        'timeout': 60000,
    })


@app.route('/api/auth/biometric/register-verify', methods=['POST'])
def biometric_register_verify():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized'}), 401
    user = db.session.get(User, user_id)
    if not user or user.is_blocked:
        return jsonify({'error': 'Account unavailable.'}), 403

    data = request.get_json(silent=True) or {}
    challenge = data.get('challenge', '')
    device_token = (data.get('device_token') or '').strip()
    if not device_token:
        return jsonify({'error': 'Encrypted device session token is missing.'}), 400

    ch = db.session.get(AuthChallenge, challenge)
    if not ch or ch.used or ch.user_id != user.id or ch.purpose != 'register' or ch.expires_at < _utc_now():
        return jsonify({'error': 'Biometric registration challenge expired or invalid.'}), 400
    ch.used = True
    db.session.commit()

    try:
        verified = verify_registration_response(
            client_data_b64=data['clientDataJSON'],
            attestation_b64=data['attestationObject'],
            expected_challenge=challenge,
            expected_rp_id=ch.rp_id,
            expected_origin=_get_expected_origin(),
        )
    except Exception as e:
        return jsonify({'error': f'Biometric verification failed: {e}'}), 400

    cred_id = verified['credential_id']
    existing = BiometricCredential.query.filter_by(credential_id=cred_id).first()
    if existing:
        existing.user_id = user.id
        existing.public_key_pem = verified['public_key_pem']
        existing.sign_count = verified['sign_count']
        existing.device_token_hash = _hash_device_token(device_token)
    else:
        db.session.add(BiometricCredential(
            user_id=user.id,
            credential_id=cred_id,
            public_key_pem=verified['public_key_pem'],
            sign_count=verified['sign_count'],
            device_label=(data.get('device_label') or 'Device Biometric')[:120],
            device_token_hash=_hash_device_token(device_token),
        ))

    if user.role == 'municipal':
        user.bound_device_id = cred_id

    db.session.commit()
    return jsonify({
        'success': True,
        'credential_id': cred_id,
        'bound_device': bool(user.bound_device_id),
    })


@app.route('/api/auth/biometric/login-options', methods=['POST'])
def biometric_login_options():
    data = request.get_json(silent=True) or {}
    cred_id = (data.get('credential_id') or '').strip()
    if not cred_id:
        return jsonify({'error': 'No biometric credential registered on this device.'}), 400

    cred = BiometricCredential.query.filter_by(credential_id=cred_id).first()
    if not cred:
        return jsonify({'error': 'Device biometric credential not recognized. Sign in with password first.'}), 404

    rp_id = _get_rp_id()
    challenge_b64 = b64url_encode(secrets.token_bytes(32))
    db.session.add(AuthChallenge(
        challenge=challenge_b64,
        user_id=cred.user_id,
        purpose='login',
        rp_id=rp_id,
        expires_at=_utc_now() + datetime.timedelta(seconds=180),
        used=False,
    ))
    db.session.commit()

    return jsonify({
        'challenge': challenge_b64,
        'rpId': rp_id,
        'allowCredentials': [{'type': 'public-key', 'id': cred.credential_id}],
        'userVerification': 'preferred',
        'timeout': 60000,
    })


@app.route('/api/auth/biometric/login-verify', methods=['POST'])
def biometric_login_verify():
    data = request.get_json(silent=True) or {}
    cred_id = (data.get('credential_id') or '').strip()
    challenge = (data.get('challenge') or '').strip()
    device_token = (data.get('device_token') or '').strip()

    cred = BiometricCredential.query.filter_by(credential_id=cred_id).first()
    if not cred:
        return jsonify({'success': False, 'message': 'Biometric credential not found.'}), 404

    ch = db.session.get(AuthChallenge, challenge)
    if not ch or ch.used or ch.user_id != cred.user_id or ch.purpose != 'login' or ch.expires_at < _utc_now():
        return jsonify({'success': False, 'message': 'Biometric login challenge expired.'}), 400
    ch.used = True
    db.session.commit()

    user = db.session.get(User, cred.user_id)
    if not user or user.is_blocked:
        return jsonify({'success': False, 'message': (user.blocked_reason if user else None) or 'Account suspended.'}), 403

    if user.role == 'municipal' and user.bound_device_id and user.bound_device_id != cred.credential_id:
        return jsonify({'success': False, 'message': 'This worker account is bound to a different physical phone.'}), 403

    if _hash_device_token(device_token) != cred.device_token_hash:
        return jsonify({'success': False, 'message': 'Encrypted device token mismatch. Please sign in with password.'}), 403

    try:
        new_sign_count = verify_assertion_response(
            client_data_b64=data['clientDataJSON'],
            auth_data_b64=data['authenticatorData'],
            signature_b64=data['signature'],
            public_key_pem=cred.public_key_pem,
            prev_sign_count=cred.sign_count,
            expected_challenge=challenge,
            expected_rp_id=ch.rp_id,
            expected_origin=_get_expected_origin(),
        )
    except Exception as e:
        return jsonify({'success': False, 'message': f'Biometric verification failed: {e}'}), 401

    cred.sign_count = new_sign_count
    cred.last_used_at = _utc_now()
    db.session.commit()

    session['user_id'] = user.id
    session['username'] = user.username
    session['role'] = user.role
    return jsonify({
        'success': True,
        'username': user.username,
        'employee_id': user.employee_id,
        'role': user.role,
        'trust_score': user.trust_score,
    })


@app.route('/api/admin/employees', methods=['GET', 'POST'])
def manage_employees():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized'}), 401
    if session.get('role') != 'municipal':
        return jsonify({'error': 'Only Municipal Corporation admins can manage Employee IDs.'}), 403

    if request.method == 'GET':
        workers = User.query.filter_by(role='municipal').order_by(User.id.asc()).all()
        return jsonify({
            'employees': [
                {
                    'id': w.id,
                    'username': w.username,
                    'employee_id': w.employee_id,
                    'device_bound': bool(w.bound_device_id),
                }
                for w in workers
            ]
        })

    data = request.get_json(silent=True) or {}
    emp_id = (data.get('employee_id') or '').strip()
    username = (data.get('username') or emp_id).strip()
    password = data.get('password') or ''
    if not emp_id or not password:
        return jsonify({'error': 'Employee ID and initial password are required.'}), 400
    if User.query.filter(db.or_(User.username == username, User.employee_id == emp_id)).first():
        return jsonify({'error': 'Employee ID or username already exists.'}), 409

    worker = User(
        username=username,
        employee_id=emp_id,
        password=generate_password_hash(password, method='pbkdf2:sha256'),
        role='municipal',
    )
    db.session.add(worker)
    db.session.commit()
    return jsonify({
        'success': True,
        'employee': {'id': worker.id, 'username': worker.username, 'employee_id': worker.employee_id}
    }), 201


@app.route('/api/admin/employees/<int:emp_user_id>/reset-device', methods=['POST'])
def reset_employee_device(emp_user_id):
    if not session.get('user_id') or session.get('role') != 'municipal':
        return jsonify({'error': 'Forbidden'}), 403
    worker = db.session.get(User, emp_user_id)
    if not worker or worker.role != 'municipal':
        return jsonify({'error': 'Worker not found'}), 404
    worker.bound_device_id = None
    BiometricCredential.query.filter_by(user_id=worker.id).delete()
    db.session.commit()
    return jsonify({'success': True})

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))

@app.route('/about')
def about():
    return render_template('about.html', user=session.get('username'), role=session.get('role', 'citizen'))

@app.route('/contact')
def contact():
    return render_template('contact.html', user=session.get('username'), role=session.get('role', 'citizen'))


def _extract_image_bytes_from_request():
    """Extract raw image bytes from multipart file upload or base64 image_data."""
    if 'image' in request.files and request.files['image'].filename != '':
        return request.files['image'].read(), None
    if 'image_data' in request.form and request.form['image_data']:
        raw = request.form['image_data']
        if ',' in raw:
            raw = raw.split(',', 1)[1]
        try:
            return base64.b64decode(raw), None
        except Exception:
            return None, ('Invalid base64 image data', 400)
    return None, ('No image provided', 400)


def _save_alert_image(rgb_img, prefix="alert"):
    """Save compressed alert thumbnail to UPLOAD_FOLDER and return its URL."""
    h, w = rgb_img.shape[:2]
    if max(h, w) > 640:
        scale = 640.0 / max(h, w)
        rgb_img = cv2.resize(rgb_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    bgr = cv2.cvtColor(rgb_img, cv2.COLOR_RGB2BGR)
    filename = f"{prefix}_{uuid.uuid4().hex[:12]}.jpg"
    out_path = os.path.join(UPLOAD_FOLDER, filename)
    cv2.imwrite(out_path, bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if os.environ.get('VERCEL'):
        return url_for('serve_tmp_upload', filename=filename)
    return url_for('static', filename=f'uploads/{filename}')


MERGE_RADIUS_METERS = 15.0
GEOFENCE_RADIUS_METERS = 20.0
SLA_HOURS = 24


def _haversine_meters(lat1, lon1, lat2, lon2):
    """Compute great-circle distance in meters between two GPS coordinates."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _compute_priority(report_count, material, is_critical_zone=False, is_escalated=False):
    score = 10 + max(0, report_count - 1) * 15
    if material in ('E-Waste', 'Organic', 'Glass'):
        score += 10
    if is_critical_zone:
        score += 25
    if is_escalated:
        score += 30
    if is_escalated or score >= 55:
        level = 'CRITICAL'
    elif score >= 35:
        level = 'HIGH'
    elif score >= 20:
        level = 'MEDIUM'
    else:
        level = 'LOW'
    return score, level


def _parse_coords(form_data):
    """Parse latitude, longitude, and optional accuracy_m from request form."""
    try:
        lat = float(form_data.get('latitude'))
        lng = float(form_data.get('longitude'))
    except (TypeError, ValueError):
        return None, None, None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None, None, None
    try:
        acc = float(form_data.get('accuracy_m')) if form_data.get('accuracy_m') else None
    except (TypeError, ValueError):
        acc = None
    return lat, lng, acc


def _consume_camera_challenge(user_id, nonce):
    """Validate and mark a single-use live-camera challenge token as consumed."""
    if not nonce:
        return False, 'Live camera capture is required (gallery uploads are blocked).'
    ch = db.session.get(CameraChallenge, nonce)
    if not ch or ch.user_id != user_id or ch.used or ch.expires_at < _utc_now():
        return False, 'Live camera session expired or invalid. Please snap a fresh live photo.'
    ch.used = True
    db.session.commit()
    return True, None


def _refresh_sla_escalations():
    """Auto-escalate open alerts that passed their 24-hour SLA deadline."""
    now = _utc_now()
    overdue = MunicipalAlert.query.filter(
        MunicipalAlert.status != 'Completed',
        MunicipalAlert.sla_due_at.isnot(None),
        MunicipalAlert.sla_due_at < now,
        MunicipalAlert.is_escalated.is_(False),
    ).all()
    if overdue:
        for a in overdue:
            a.is_escalated = True
            a.priority_score, a.priority_level = _compute_priority(
                a.report_count or 1, a.material, bool(a.is_critical_zone), is_escalated=True
            )
        db.session.commit()


def _serialize_alert(a):
    now = _utc_now()
    sla_due = a.sla_due_at or (a.created_at + datetime.timedelta(hours=SLA_HOURS))
    seconds_remaining = 0 if a.status == 'Completed' else max(0, int((sla_due - now).total_seconds()))
    return {
        'id': a.id,
        'code': f"ALT-{a.id:04d}",
        'reporter': a.reporter_name,
        'material': a.material,
        'confidence': a.confidence,
        'location': a.location,
        'description': a.description or '',
        'image_url': a.image_url,
        'after_image_url': a.after_image_url,
        'latitude': a.latitude,
        'longitude': a.longitude,
        'completion_distance_m': a.completion_distance_m,
        'report_count': a.report_count or 1,
        'priority_score': a.priority_score or 10,
        'priority_level': a.priority_level or 'LOW',
        'is_critical_zone': bool(a.is_critical_zone),
        'sla_due_at': sla_due.strftime("%d %b %Y %H:%M"),
        'seconds_remaining': seconds_remaining,
        'is_escalated': bool(a.is_escalated) and a.status != 'Completed',
        'status': a.status,
        'created_at': a.created_at.strftime("%d %b %Y %H:%M"),
        'completed_at': a.completed_at.strftime("%d %b %Y %H:%M") if a.completed_at else None,
        'completed_by': a.completed_by,
    }


@app.route('/api/camera/challenge', methods=['GET'])
def get_camera_challenge():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized. Please log in first.'}), 401
    purpose = request.args.get('purpose', 'report')[:30]
    nonce = uuid.uuid4().hex
    ch = CameraChallenge(
        nonce=nonce,
        user_id=user_id,
        purpose=purpose,
        expires_at=_utc_now() + datetime.timedelta(seconds=300),
        used=False,
    )
    db.session.add(ch)
    db.session.commit()
    return jsonify({'nonce': nonce, 'expires_in': 300})


@app.route('/api/alerts', methods=['GET', 'POST'])
def handle_alerts():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized. Please log in first.'}), 401

    role = session.get('role', 'citizen')

    if request.method == 'GET':
        _refresh_sla_escalations()
        if role == 'municipal':
            alerts = MunicipalAlert.query.order_by(
                db.case((MunicipalAlert.status == 'Pending', 0), else_=1),
                MunicipalAlert.is_escalated.desc(),
                MunicipalAlert.priority_score.desc(),
                MunicipalAlert.created_at.asc(),
            ).limit(50).all()
        else:
            merged_ids = [
                r.alert_id for r in AlertReport.query.filter_by(reporter_id=user_id).all()
            ]
            cond = MunicipalAlert.reporter_id == user_id
            if merged_ids:
                cond = db.or_(cond, MunicipalAlert.id.in_(merged_ids))
            alerts = MunicipalAlert.query.filter(cond).order_by(
                MunicipalAlert.created_at.desc()
            ).limit(30).all()

        pending_count = sum(1 for a in alerts if a.status == 'Pending')
        completed_count = sum(1 for a in alerts if a.status == 'Completed')
        escalated_count = sum(1 for a in alerts if a.is_escalated and a.status == 'Pending')
        user_obj = db.session.get(User, user_id)
        return jsonify({
            'role': role,
            'trust_score': user_obj.trust_score if user_obj else 100,
            'biometric_bound': bool(user_obj and user_obj.bound_device_id),
            'pending_count': pending_count,
            'completed_count': completed_count,
            'escalated_count': escalated_count,
            'alerts': [_serialize_alert(a) for a in alerts]
        })

    # POST: create or merge into a nearby civic waste alert
    reporter = db.session.get(User, user_id)
    if not reporter or reporter.is_blocked:
        session.clear()
        return jsonify({
            'error': (reporter.blocked_reason if reporter else None) or 'Account suspended due to spam uploads.',
            'account_blocked': True,
        }), 403

    location = (request.form.get('location') or '').strip()
    description = (request.form.get('description') or '').strip()[:300]
    is_critical_zone = request.form.get('is_critical_zone') in ('1', 'true', 'True', 'yes')
    source_mode = (request.form.get('source') or '').strip()

    lat, lng, acc = _parse_coords(request.form)
    if (lat is None or lng is None) and not location:
        return jsonify({'error': 'Please enter a road address or allow GPS location access.'}), 400
    if not location and lat is not None and lng is not None:
        location = f"GPS ({lat:.5f}, {lng:.5f})"

    raw_nonce = (request.form.get('capture_nonce') or '').strip()
    if raw_nonce:
        nonce_ok, nonce_err = _consume_camera_challenge(user_id, raw_nonce)
        if not nonce_ok:
            return jsonify({'error': nonce_err}), 403
    elif source_mode != 'upload' or not location:
        return jsonify({'error': 'Live camera capture is required (or provide a road address with an uploaded photo).'}), 403

    image_bytes, err = _extract_image_bytes_from_request()
    if err:
        return jsonify({'error': err[0]}), err[1]

    rgb_img = decode_image_from_buffer(image_bytes)
    if rgb_img is None:
        return jsonify({'error': 'Could not decode captured photo.'}), 400

    # AI clarity + waste presence gate (rejects blur, dark/blank frames, and spam)
    check = get_classifier().inspect_for_alert(rgb_img, require_waste=True)
    if not check['accepted']:
        reporter.trust_score = max(0, (reporter.trust_score if reporter.trust_score is not None else 100) - 25)
        if reporter.trust_score <= 25:
            reporter.is_blocked = True
            reporter.blocked_reason = 'Account automatically suspended due to repeated spam or non-waste uploads.'
            db.session.commit()
            session.clear()
            return jsonify({
                'error': f"{check['reason']} Trust Score dropped to {reporter.trust_score}; account suspended.",
                'rejected_spam': True,
                'account_blocked': True,
                'trust_score': reporter.trust_score,
            }), 403
        db.session.commit()
        return jsonify({
            'error': f"{check['reason']} (Trust Score: {reporter.trust_score}/100)",
            'rejected_spam': True,
            'trust_score': reporter.trust_score,
        }), 422

    # Valid waste report rewards citizen Trust Score
    if reporter.role == 'citizen':
        reporter.trust_score = min(150, (reporter.trust_score if reporter.trust_score is not None else 100) + 5)

    pred = check['prediction']
    material = pred['category']
    confidence = pred['confidence']
    image_url = _save_alert_image(rgb_img, prefix='before')

    # Smart 15m duplicate merging against open alerts (when GPS is available)
    matched_alert = None
    min_dist = MERGE_RADIUS_METERS + 1.0
    if lat is not None and lng is not None:
        open_alerts = MunicipalAlert.query.filter(
            MunicipalAlert.status != 'Completed',
            MunicipalAlert.latitude.isnot(None),
            MunicipalAlert.longitude.isnot(None),
        ).all()

        for candidate in open_alerts:
            d = _haversine_meters(lat, lng, candidate.latitude, candidate.longitude)
            if d <= MERGE_RADIUS_METERS and d < min_dist:
                min_dist = d
                matched_alert = candidate

    if matched_alert is not None:
        already_reported = AlertReport.query.filter_by(
            alert_id=matched_alert.id, reporter_id=user_id
        ).first()
        if not already_reported:
            matched_alert.report_count = (matched_alert.report_count or 1) + 1
            rep = AlertReport(
                alert_id=matched_alert.id,
                reporter_id=user_id,
                reporter_name=session.get('username', 'Citizen'),
                latitude=lat,
                longitude=lng,
                image_url=image_url,
            )
            db.session.add(rep)
        if is_critical_zone:
            matched_alert.is_critical_zone = True
        matched_alert.priority_score, matched_alert.priority_level = _compute_priority(
            matched_alert.report_count,
            matched_alert.material,
            bool(matched_alert.is_critical_zone),
            bool(matched_alert.is_escalated),
        )
        db.session.commit()
        return jsonify({
            'success': True,
            'merged': True,
            'merge_distance_m': round(min_dist, 1),
            'trust_score': reporter.trust_score,
            'alert': _serialize_alert(matched_alert),
        }), 200

    now = _utc_now()
    score, level = _compute_priority(1, material, is_critical_zone, is_escalated=False)
    alert = MunicipalAlert(
        reporter_id=user_id,
        reporter_name=session.get('username', 'Citizen'),
        material=material,
        confidence=confidence,
        location=location[:150],
        description=description,
        image_url=image_url,
        latitude=lat,
        longitude=lng,
        accuracy_m=acc,
        report_count=1,
        priority_score=score,
        priority_level=level,
        is_critical_zone=is_critical_zone,
        sla_due_at=now + datetime.timedelta(hours=SLA_HOURS),
        is_escalated=False,
        status='Pending',
        created_at=now,
    )
    db.session.add(alert)
    db.session.flush()
    db.session.add(AlertReport(
        alert_id=alert.id,
        reporter_id=user_id,
        reporter_name=session.get('username', 'Citizen'),
        latitude=lat,
        longitude=lng,
        image_url=image_url,
    ))
    db.session.commit()
    return jsonify({
        'success': True,
        'merged': False,
        'trust_score': reporter.trust_score,
        'alert': _serialize_alert(alert),
    }), 201


@app.route('/api/alerts/<int:alert_id>/complete', methods=['POST'])
def complete_alert(alert_id):
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized. Please log in first.'}), 401
    if session.get('role') != 'municipal':
        return jsonify({'error': 'Only Municipal Corporation accounts can mark tasks completed.'}), 403

    alert = db.session.get(MunicipalAlert, alert_id)
    if not alert:
        return jsonify({'error': 'Alert not found.'}), 404
    if alert.status == 'Completed':
        return jsonify({'success': True, 'alert': _serialize_alert(alert)})

    # 1. Live-camera token check (blocks gallery uploads)
    nonce_ok, nonce_err = _consume_camera_challenge(user_id, (request.form.get('capture_nonce') or '').strip())
    if not nonce_ok:
        return jsonify({'error': nonce_err}), 403

    # 2. Worker GPS 20m geofence verification (required whenever the ticket has GPS coordinates)
    w_lat, w_lng, _ = _parse_coords(request.form)
    dist_m = 0.0
    if alert.latitude is not None and alert.longitude is not None:
        if w_lat is None or w_lng is None:
            return jsonify({'error': 'Live worker GPS coordinates are required to close this geofenced ticket.'}), 400
        dist_m = _haversine_meters(w_lat, w_lng, alert.latitude, alert.longitude)
        if dist_m > GEOFENCE_RADIUS_METERS:
            return jsonify({
                'error': f"Geofence check failed: you are {dist_m:.1f}m away from the waste site (must be within {int(GEOFENCE_RADIUS_METERS)}m).",
                'distance_m': round(dist_m, 1),
            }), 403

    # 3. Live "After" photo clarity verification
    image_bytes, err = _extract_image_bytes_from_request()
    if err:
        return jsonify({'error': 'A live "After" cleanup photo is required.'}), 400
    rgb_img = decode_image_from_buffer(image_bytes)
    if rgb_img is None:
        return jsonify({'error': 'Could not decode "After" photo.'}), 400
    clarity = get_classifier().inspect_for_alert(rgb_img, require_waste=False)
    if not clarity['accepted']:
        return jsonify({'error': clarity['reason']}), 422

    after_url = _save_alert_image(rgb_img, prefix='after')
    now = _utc_now()
    alert.after_image_url = after_url
    alert.completed_lat = w_lat
    alert.completed_lng = w_lng
    alert.completion_distance_m = round(dist_m, 1)
    alert.status = 'Completed'
    alert.is_escalated = False
    alert.completed_at = now
    alert.completed_by = session.get('username')

    # Notify every citizen who reported or merged into this ticket
    reporter_ids = {alert.reporter_id}
    for rep in AlertReport.query.filter_by(alert_id=alert.id).all():
        reporter_ids.add(rep.reporter_id)

    for rid in reporter_ids:
        rep_user = db.session.get(User, rid)
        if rep_user and rep_user.role == 'citizen' and not rep_user.is_blocked:
            rep_user.trust_score = min(150, (rep_user.trust_score if rep_user.trust_score is not None else 100) + 10)
        db.session.add(Notification(
            user_id=rid,
            alert_id=alert.id,
            title=f"Waste Cleaned: ALT-{alert.id:04d}",
            message=f"Municipal team cleaned the {alert.material} waste at {alert.location} (verified {dist_m:.1f}m on-site).",
            before_image_url=alert.image_url,
            after_image_url=after_url,
        ))

    db.session.commit()
    return jsonify({'success': True, 'alert': _serialize_alert(alert)})


@app.route('/api/notifications', methods=['GET'])
def get_notifications():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'unread_count': 0, 'notifications': []})
    items = Notification.query.filter_by(user_id=user_id).order_by(
        Notification.created_at.desc()
    ).limit(20).all()
    unread = sum(1 for n in items if not n.is_read)
    return jsonify({
        'unread_count': unread,
        'notifications': [
            {
                'id': n.id,
                'alert_id': n.alert_id,
                'title': n.title,
                'message': n.message,
                'before_image_url': n.before_image_url,
                'after_image_url': n.after_image_url,
                'is_read': n.is_read,
                'created_at': n.created_at.strftime("%d %b %Y %H:%M"),
            }
            for n in items
        ],
    })


@app.route('/api/notifications/read', methods=['POST'])
def mark_notifications_read():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'Unauthorized'}), 401
    Notification.query.filter_by(user_id=user_id, is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify({'success': True})

@app.route('/uploads/<path:filename>')
def serve_tmp_upload(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)


@app.route('/classify', methods=['POST'])
def classify():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized. Please log in first.'}), 401

    try:
        image_bytes, err = _extract_image_bytes_from_request()
        if err:
            return jsonify({'error': err[0]}), err[1]

        # Decode image preserving full resolution for multi-crop inference
        processed_img = decode_image_from_buffer(image_bytes)
        if processed_img is None:
            return jsonify({'error': 'Image preprocessing failed'}), 500
        
        # Predict
        classifier = get_classifier()
        result = classifier.predict(processed_img)
        
        # PERSIST: Save to database
        new_scan = Scan(
            user_id=session.get('user_id'),
            material=result['category'],
            confidence=result['confidence'],
            location="Smart Bin #1"
        )
        db.session.add(new_scan)
        db.session.commit()
        
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/history')
def get_history():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify([])

    # Only return real logs that were scanned previously by this user
    scans = Scan.query.filter_by(user_id=user_id).order_by(Scan.timestamp.desc()).limit(20).all()
    history = []
    for s in scans:
        history.append({
            'id': f"SCN-{s.id:04d}",
            'location': s.location,
            'material': s.material,
            'confidence': s.confidence,
            'timestamp': s.timestamp.strftime("%d %b %Y %H:%M"),
            'status': 'Processed'
        })
    return jsonify(history)

@app.route('/api/stats')
def get_stats():
    """Real-time dashboard stats (civic alert ops for municipal, personal scans for citizens)."""
    user_id = session.get('user_id')
    role = session.get('role', 'citizen')

    today = _utc_now().date()
    trend_labels = [(today - datetime.timedelta(days=i)).strftime('%a') for i in range(6, -1, -1)]
    categories = CATEGORIES

    if not user_id:
        return jsonify({
            'mode': 'citizen',
            'total_scans': 0,
            'composition': [0]*len(categories),
            'composition_labels': categories,
            'trend_labels': trend_labels,
            'trend_data': [0]*7
        })

    if role == 'municipal':
        _refresh_sla_escalations()
        all_alerts = MunicipalAlert.query.all()
        total_alerts = len(all_alerts)
        pending_count = sum(1 for a in all_alerts if a.status == 'Pending')
        completed_count = sum(1 for a in all_alerts if a.status == 'Completed')
        escalated_count = sum(1 for a in all_alerts if a.is_escalated and a.status == 'Pending')
        critical_high_count = sum(1 for a in all_alerts if a.status == 'Pending' and a.priority_level in ('CRITICAL', 'HIGH'))
        merged_reports_total = sum((a.report_count or 1) for a in all_alerts)

        composition = [sum(1 for a in all_alerts if a.material == cat) for cat in categories]
        trend_data = [
            sum(1 for a in all_alerts if a.created_at and a.created_at.date() == (today - datetime.timedelta(days=i)))
            for i in range(6, -1, -1)
        ]
        return jsonify({
            'mode': 'municipal',
            'total_scans': total_alerts,
            'pending_count': pending_count,
            'completed_count': completed_count,
            'escalated_count': escalated_count,
            'critical_high_count': critical_high_count,
            'merged_reports_total': merged_reports_total,
            'composition': composition,
            'composition_labels': categories,
            'trend_labels': trend_labels,
            'trend_data': trend_data,
        })

    base_query = Scan.query.filter_by(user_id=user_id)
    total_scans = base_query.count()

    # Material breakdown for donut chart
    composition = []
    for cat in categories:
        count = base_query.filter_by(material=cat).count()
        composition.append(count)

    # Daily trend for last 7 days
    trend_data = []
    for i in range(6, -1, -1):
        day = today - datetime.timedelta(days=i)
        count = base_query.filter(
            db.func.date(Scan.timestamp) == day
        ).count()
        trend_data.append(count)

    return jsonify({
        'mode': 'citizen',
        'total_scans': total_scans,
        'composition': composition,
        'composition_labels': categories,
        'trend_labels': trend_labels,
        'trend_data': trend_data
    })


# Pre-warm ONNX + PyTorch classifier in background so first scan has zero cold-start lag
threading.Thread(target=get_classifier, daemon=True).start()

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
