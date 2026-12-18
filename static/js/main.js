document.addEventListener('DOMContentLoaded', () => {
    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('file-input');
    const uploadBtn = document.getElementById('upload-btn');
    const cameraBtn = document.getElementById('camera-btn');
    const loading = document.getElementById('loading');
    const resultSection = document.getElementById('result-section');
    const previewImg = document.getElementById('preview-img');
    const video = document.getElementById('video');
    const canvas = document.getElementById('canvas');
    const cameraContainer = document.getElementById('camera-container');

    const loginModal = document.getElementById('login-modal');
    const showLoginBtn = document.getElementById('show-login');
    const closeLoginBtn = document.getElementById('close-login');
    const loginForm = document.getElementById('form-login');
    const signupForm = document.getElementById('form-signup');

    // -- Encrypted Device Keystore (WebCrypto AES-GCM + IndexedDB) & WebAuthn Helpers --
    function b64urlToBuf(b64url) {
        const pad = '='.repeat((4 - (b64url.length % 4)) % 4);
        const bin = atob((b64url + pad).replace(/-/g, '+').replace(/_/g, '/'));
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        return bytes.buffer;
    }

    function bufToB64url(buf) {
        const bytes = new Uint8Array(buf);
        let bin = '';
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }

    function openKeystoreDb() {
        return new Promise((resolve, reject) => {
            if (!window.indexedDB) return reject(new Error('IndexedDB unavailable'));
            const req = indexedDB.open('ecosort_keystore', 1);
            req.onupgradeneeded = () => {
                const db = req.result;
                if (!db.objectStoreNames.contains('keys')) db.createObjectStore('keys');
                if (!db.objectStoreNames.contains('tokens')) db.createObjectStore('tokens');
            };
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(req.error);
        });
    }

    async function getOrCreateAesKey(db) {
        const existing = await new Promise((resolve) => {
            const tx = db.transaction('keys', 'readonly');
            const req = tx.objectStore('keys').get('device_aes');
            req.onsuccess = () => resolve(req.result || null);
            req.onerror = () => resolve(null);
        });
        if (existing) return existing;
        const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
        await new Promise((resolve, reject) => {
            const tx = db.transaction('keys', 'readwrite');
            tx.objectStore('keys').put(key, 'device_aes');
            tx.oncomplete = resolve;
            tx.onerror = () => reject(tx.error);
        });
        return key;
    }

    async function saveEncryptedSessionRecord(record) {
        try {
            if (!window.crypto?.subtle) {
                localStorage.setItem('ecosort_bio_meta', JSON.stringify(record));
                return;
            }
            const db = await openKeystoreDb();
            const key = await getOrCreateAesKey(db);
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const encoded = new TextEncoder().encode(record.device_token);
            const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, encoded);
            const stored = {
                credential_id: record.credential_id || null,
                username: record.username,
                role: record.role,
                iv: Array.from(iv),
                cipher: Array.from(new Uint8Array(cipher)),
            };
            await new Promise((resolve, reject) => {
                const tx = db.transaction('tokens', 'readwrite');
                tx.objectStore('tokens').put(stored, 'active_device');
                tx.oncomplete = resolve;
                tx.onerror = () => reject(tx.error);
            });
        } catch (err) {
            console.warn('Keystore save fallback:', err);
            localStorage.setItem('ecosort_bio_meta', JSON.stringify(record));
        }
    }

    async function loadEncryptedSessionRecord() {
        try {
            if (!window.crypto?.subtle) {
                const raw = localStorage.getItem('ecosort_bio_meta');
                return raw ? JSON.parse(raw) : null;
            }
            const db = await openKeystoreDb();
            const stored = await new Promise((resolve) => {
                const tx = db.transaction('tokens', 'readonly');
                const req = tx.objectStore('tokens').get('active_device');
                req.onsuccess = () => resolve(req.result || null);
                req.onerror = () => resolve(null);
            });
            if (!stored) return null;
            const key = await getOrCreateAesKey(db);
            const plain = await crypto.subtle.decrypt(
                { name: 'AES-GCM', iv: new Uint8Array(stored.iv) },
                key,
                new Uint8Array(stored.cipher)
            );
            return {
                credential_id: stored.credential_id,
                username: stored.username,
                role: stored.role,
                device_token: new TextDecoder().decode(plain),
            };
        } catch (err) {
            return null;
        }
    }

    async function refreshBiometricLoginUI() {
        const box = document.getElementById('biometric-login-box');
        const label = document.getElementById('biometric-saved-label');
        if (!box || !label) return;
        const rec = await loadEncryptedSessionRecord();
        if (rec && rec.credential_id && rec.device_token && window.PublicKeyCredential) {
            const roleText = rec.role === 'municipal' ? 'Municipal Corp' : 'Citizen';
            label.innerHTML = `<i class="fas fa-key"></i> Saved key for <strong>${rec.username}</strong> (${roleText})`;
            box.style.display = 'block';
        } else {
            box.style.display = 'none';
        }
    }

    // Check if redirecting from other pages requests showing the login modal
    if (window.location.search.includes('login=true') || window.location.hash === '#login') {
        if (loginModal) {
            loginModal.style.display = 'flex';
            refreshBiometricLoginUI();
        }
    }

    // -- Authentication --
    if (showLoginBtn) {
        showLoginBtn.addEventListener('click', (e) => {
            e.preventDefault();
            loginModal.style.display = 'flex';
            refreshBiometricLoginUI();
        });
    }

    if (closeLoginBtn) {
        closeLoginBtn.addEventListener('click', () => {
            loginModal.style.display = 'none';
        });
    }

    if (loginModal) {
        loginModal.addEventListener('click', (e) => {
            if (e.target === loginModal) {
                loginModal.style.display = 'none';
            }
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && loginModal.style.display === 'flex') {
                loginModal.style.display = 'none';
            }
        });
    }

    if (loginForm) {
        loginForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const username = document.getElementById('login-user').value;
            const password = document.getElementById('login-pass').value;
            const role     = document.getElementById('auth-role')?.value || 'citizen';
            const existingRec = await loadEncryptedSessionRecord();

            try {
                const response = await fetch('/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        username,
                        password,
                        role,
                        credential_id: existingRec?.credential_id || '',
                    })
                });
                const data = await response.json();
                if (data.success) {
                    const keepCredId = (existingRec && existingRec.username === data.username) ? existingRec.credential_id : null;
                    await saveEncryptedSessionRecord({
                        credential_id: keepCredId,
                        username: data.username,
                        role: data.role,
                        device_token: data.device_token,
                    });
                    if (!keepCredId && window.PublicKeyCredential) {
                        sessionStorage.setItem('ecosort_prompt_bio', '1');
                    }
                    location.reload();
                } else {
                    const errEl = document.getElementById('login-error');
                    if (errEl) { errEl.textContent = data.message; errEl.style.display = 'block'; }
                }
            } catch (err) {
                const errEl = document.getElementById('login-error');
                if (errEl) { errEl.textContent = 'Login failed. Try again.'; errEl.style.display = 'block'; }
            }
        });
    }

    // -- Sign Up (Citizen Only) --
    if (signupForm) {
        signupForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const username = document.getElementById('signup-user').value.trim();
            const password = document.getElementById('signup-pass').value;
            const confirm  = document.getElementById('signup-confirm').value;
            const role     = document.getElementById('auth-role')?.value || 'citizen';
            const msgEl    = document.getElementById('signup-msg');
            msgEl.style.display = 'none';
            if (!username || !password) {
                msgEl.textContent = 'Please fill in all fields.';
                msgEl.style.display = 'block'; return;
            }
            if (password !== confirm) {
                msgEl.textContent = 'Passwords do not match.';
                msgEl.style.display = 'block'; return;
            }
            try {
                const res = await fetch('/register', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, password, role })
                });
                const data = await res.json();
                if (data.success) {
                    await saveEncryptedSessionRecord({
                        credential_id: null,
                        username: data.username,
                        role: data.role,
                        device_token: data.device_token,
                    });
                    if (window.PublicKeyCredential) {
                        sessionStorage.setItem('ecosort_prompt_bio', '1');
                    }
                    location.reload();
                } else {
                    msgEl.textContent = data.message;
                    msgEl.style.color = '#ef4444';
                    msgEl.style.display = 'block';
                }
            } catch (err) {
                msgEl.textContent = 'Registration failed. Try again.';
                msgEl.style.display = 'block';
            }
        });
    }

    // -- One-Tap Biometric Login (WebAuthn Assertion + Encrypted Token) --
    const bioLoginBtn = document.getElementById('do-biometric-login');
    if (bioLoginBtn) {
        bioLoginBtn.addEventListener('click', async () => {
            const errEl = document.getElementById('biometric-login-error');
            if (errEl) errEl.style.display = 'none';
            if (window.location.hostname === '127.0.0.1') {
                const localhostUrl = window.location.href.replace('127.0.0.1', 'localhost');
                if (errEl) {
                    errEl.innerHTML = `Browser WebAuthn requires <code>localhost</code>. <a href="${localhostUrl}" style="color:var(--primary);text-decoration:underline;">Switch to localhost</a>`;
                    errEl.style.display = 'block';
                }
                return;
            }
            try {
                bioLoginBtn.disabled = true;
                bioLoginBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Waiting for Biometric...';
                const rec = await loadEncryptedSessionRecord();
                if (!rec || !rec.credential_id || !rec.device_token) {
                    throw new Error('No biometric key saved on this device. Sign in with password first.');
                }
                const optRes = await fetch('/api/auth/biometric/login-options', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ credential_id: rec.credential_id }),
                });
                const opts = await optRes.json();
                if (!optRes.ok) throw new Error(opts.error || 'Could not start biometric login.');

                const assertion = await navigator.credentials.get({
                    publicKey: {
                        challenge: b64urlToBuf(opts.challenge),
                        rpId: opts.rpId,
                        allowCredentials: opts.allowCredentials.map(c => ({
                            type: c.type,
                            id: b64urlToBuf(c.id),
                        })),
                        userVerification: opts.userVerification || 'preferred',
                        timeout: opts.timeout || 60000,
                    }
                });

                const verifyRes = await fetch('/api/auth/biometric/login-verify', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        credential_id: bufToB64url(assertion.rawId),
                        challenge: opts.challenge,
                        device_token: rec.device_token,
                        clientDataJSON: bufToB64url(assertion.response.clientDataJSON),
                        authenticatorData: bufToB64url(assertion.response.authenticatorData),
                        signature: bufToB64url(assertion.response.signature),
                    }),
                });
                const verifyData = await verifyRes.json();
                if (!verifyData.success) throw new Error(verifyData.message || 'Biometric login failed.');
                location.reload();
            } catch (err) {
                if (errEl) {
                    errEl.textContent = err.message || 'Biometric login canceled or failed.';
                    errEl.style.display = 'block';
                }
                bioLoginBtn.disabled = false;
                bioLoginBtn.innerHTML = '<i class="fas fa-fingerprint"></i> One-Tap Biometric Login';
            }
        });
    }

    // -- Biometric Enrollment Flow (Post-Login Prompt + Navbar Button) --
    const bioPromptModal = document.getElementById('biometric-prompt-modal');
    const confirmBioBtn = document.getElementById('confirm-enable-biometric');
    const skipBioBtn = document.getElementById('skip-enable-biometric');
    const navBioBtn = document.getElementById('nav-biometric-btn');

    async function enrollBiometrics() {
        const errEl = document.getElementById('biometric-prompt-error');
        if (errEl) errEl.style.display = 'none';
        if (!window.PublicKeyCredential) {
            if (errEl) {
                errEl.textContent = 'This browser does not support WebAuthn Biometrics.';
                errEl.style.display = 'block';
            }
            return;
        }
        if (window.location.hostname === '127.0.0.1') {
            const localhostUrl = window.location.href.replace('127.0.0.1', 'localhost');
            if (errEl) {
                errEl.innerHTML = `Native Fingerprint / Windows Hello requires <code>localhost</code> instead of <code>127.0.0.1</code>. <a href="${localhostUrl}" style="color:var(--primary);text-decoration:underline;">Open on localhost:5000</a>`;
                errEl.style.display = 'block';
            }
            return;
        }

        const rec = await loadEncryptedSessionRecord();
        if (!rec || !rec.device_token) {
            if (errEl) {
                errEl.textContent = 'Please log out and sign in once with your password to initialize the device token.';
                errEl.style.display = 'block';
            }
            return;
        }

        try {
            confirmBioBtn.disabled = true;
            confirmBioBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Touch Sensor...';
            const optRes = await fetch('/api/auth/biometric/register-options');
            const opts = await optRes.json();
            if (!optRes.ok) throw new Error(opts.error || 'Could not fetch biometric options.');

            const cred = await navigator.credentials.create({
                publicKey: {
                    challenge: b64urlToBuf(opts.challenge),
                    rp: opts.rp,
                    user: {
                        id: b64urlToBuf(opts.user.id),
                        name: opts.user.name,
                        displayName: opts.user.displayName,
                    },
                    pubKeyCredParams: opts.pubKeyCredParams,
                    authenticatorSelection: opts.authenticatorSelection,
                    timeout: opts.timeout || 60000,
                }
            });

            const verRes = await fetch('/api/auth/biometric/register-verify', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    challenge: opts.challenge,
                    device_token: rec.device_token,
                    device_label: navigator.userAgent.slice(0, 80),
                    clientDataJSON: bufToB64url(cred.response.clientDataJSON),
                    attestationObject: bufToB64url(cred.response.attestationObject),
                }),
            });
            const verData = await verRes.json();
            if (!verData.success) throw new Error(verData.error || 'Biometric registration failed.');

            await saveEncryptedSessionRecord({
                credential_id: verData.credential_id,
                username: rec.username,
                role: rec.role,
                device_token: rec.device_token,
            });
            if (bioPromptModal) bioPromptModal.style.display = 'none';
            if (navBioBtn) navBioBtn.style.display = 'none';
            location.reload();
        } catch (err) {
            if (errEl) {
                errEl.textContent = err.message || 'Biometric setup canceled or unsupported on this device.';
                errEl.style.display = 'block';
            }
            confirmBioBtn.disabled = false;
            confirmBioBtn.innerHTML = '<i class="fas fa-fingerprint"></i> Enable Now';
        }
    }

    if (confirmBioBtn) confirmBioBtn.addEventListener('click', enrollBiometrics);
    if (skipBioBtn) {
        skipBioBtn.addEventListener('click', () => {
            if (bioPromptModal) bioPromptModal.style.display = 'none';
        });
    }
    if (navBioBtn) {
        navBioBtn.addEventListener('click', () => {
            if (bioPromptModal) bioPromptModal.style.display = 'flex';
        });
    }

    (async function initBiometricBanner() {
        const alertsEl = document.getElementById('municipal-alerts');
        if (!alertsEl || !window.PublicKeyCredential) return;
        const rec = await loadEncryptedSessionRecord();
        if (!rec || !rec.credential_id) {
            if (navBioBtn) navBioBtn.style.display = 'inline-flex';
            if (sessionStorage.getItem('ecosort_prompt_bio') === '1' && bioPromptModal) {
                sessionStorage.removeItem('ecosort_prompt_bio');
                bioPromptModal.style.display = 'flex';
            }
        }
    })();

    // -- File Upload Logic (only when user is logged in) --
    if (uploadBtn && fileInput) {
        uploadBtn.addEventListener('click', () => fileInput.click());

        fileInput.addEventListener('change', (e) => {
            if (e.target.files.length > 0) {
                handleFile(e.target.files[0]);
                fileInput.value = '';
            }
        });
    }

    if (dropZone && fileInput) {
        dropZone.addEventListener('click', () => fileInput.click());

        dropZone.addEventListener('dragover', (e) => {
            e.preventDefault();
            dropZone.classList.add('dragover');
        });

        dropZone.addEventListener('dragleave', () => {
            dropZone.classList.remove('dragover');
        });

        dropZone.addEventListener('drop', (e) => {
            e.preventDefault();
            dropZone.classList.remove('dragover');
            if (e.dataTransfer.files.length > 0) {
                handleFile(e.dataTransfer.files[0]);
            }
        });
    }

    function handleFile(file) {
        if (!file.type.startsWith('image/')) {
            alert('Please upload an image file.');
            return;
        }

        const reader = new FileReader();
        reader.onload = (e) => {
            previewImg.src = e.target.result;
            classifyImage(file);
        };
        reader.readAsDataURL(file);
    }

    // -- Camera Capture Logic (only when user is logged in) --
    let activeLiveNonce = null;
    if (cameraBtn) {
        cameraBtn.addEventListener('click', async () => {
            try {
                if (cameraBtn.innerText.includes('Capture Live')) {
                    let stream;
                    try {
                        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
                    } catch (_) {
                        stream = await navigator.mediaDevices.getUserMedia({ video: true });
                    }
                    video.srcObject = stream;

                    // Issue single-use live-camera challenge token & auto-fetch GPS
                    activeLiveNonce = null;
                    fetch('/api/camera/challenge?purpose=report')
                        .then(r => r.ok ? r.json() : null)
                        .then(d => { if (d && d.nonce) activeLiveNonce = d.nonce; })
                        .catch(() => {});
                    if (typeof refreshCitizenGps === 'function') refreshCitizenGps();

                    const classifierMain = dropZone.closest('main') || dropZone.parentNode;
                    classifierMain.insertBefore(cameraContainer, loading);
                    cameraContainer.style.display = 'block';

                    dropZone.style.display = 'none';
                    cameraBtn.innerHTML = '<i class="fas fa-camera"></i> Capture Frame';
                } else {
                    const context = canvas.getContext('2d');
                    canvas.width = video.videoWidth;
                    canvas.height = video.videoHeight;
                    context.drawImage(video, 0, 0, canvas.width, canvas.height);

                    const dataUrl = canvas.toDataURL('image/jpeg', 0.9);
                    previewImg.src = dataUrl;

                    const stream = video.srcObject;
                    if (stream) stream.getTracks().forEach(track => track.stop());
                    video.srcObject = null;
                    cameraContainer.style.display = 'none';
                    dropZone.style.display = 'block';
                    cameraBtn.innerHTML = '<i class="fas fa-camera"></i> Capture Live';

                    classifyImageBase64(dataUrl, activeLiveNonce);
                    activeLiveNonce = null;
                }
            } catch (err) {
                console.error("Camera error:", err);
                alert("Could not access camera. Please check permissions.");
            }
        });
    }

    let lastScanPayload = { file: null, dataUrl: null, result: null, isLiveCapture: false, captureNonce: null };

    // -- API Call (File Upload) --
    async function classifyImage(file) {
        loading.style.display = 'block';
        resultSection.style.display = 'none';
        lastScanPayload = { file, dataUrl: null, result: null, isLiveCapture: false, captureNonce: null };

        const formData = new FormData();
        formData.append('image', file);

        try {
            const response = await fetch('/classify', {
                method: 'POST',
                body: formData
            });

            const data = await response.json();

            if (data.error) {
                alert('Classification failed: ' + data.error);
            } else {
                lastScanPayload.result = data;
                displayResult(data);
                fetchHistory();
                if (typeof loadDashboardStats === 'function') { loadDashboardStats(); }
            }
        } catch (err) {
            console.error('API Error:', err);
            alert('An error occurred while connecting to the server.');
        } finally {
            loading.style.display = 'none';
        }
    }

    // -- API Call (Base64 Camera Capture) --
    async function classifyImageBase64(dataUrl, captureNonce) {
        loading.style.display = 'block';
        resultSection.style.display = 'none';
        lastScanPayload = { file: null, dataUrl, result: null, isLiveCapture: true, captureNonce: captureNonce || null };

        const formData = new FormData();
        formData.append('image_data', dataUrl);

        try {
            const response = await fetch('/classify', {
                method: 'POST',
                body: formData
            });

            const data = await response.json();

            if (data.error) {
                alert('Classification failed: ' + data.error);
            } else {
                lastScanPayload.result = data;
                displayResult(data);
                fetchHistory();
                if (typeof loadDashboardStats === 'function') { loadDashboardStats(); }
            }
        } catch (err) {
            console.error('API Error:', err);
            alert('An error occurred while connecting to the server.');
        } finally {
            loading.style.display = 'none';
        }
    }

    function displayResult(data) {
        document.getElementById('res-category').innerText = data.category;
        document.getElementById('res-confidence').innerText = data.confidence;
        
        const fill = document.getElementById('confidence-fill');
        fill.style.width = '0%';
        setTimeout(() => {
            fill.style.width = data.confidence;
        }, 100);

        document.getElementById('res-method').innerText = data.instructions.recycling_method;
        document.getElementById('res-tip').innerText = data.instructions.disposal_tip;
        document.getElementById('res-impact').innerText = data.instructions.environmental_impact;

        const alertFeedback = document.getElementById('alert-feedback');
        if (alertFeedback) { alertFeedback.style.display = 'none'; }
        const liveNote = document.getElementById('live-camera-required-note');
        const sendAlertBtn = document.getElementById('send-alert-btn');
        if (sendAlertBtn) {
            if (liveNote) {
                liveNote.style.display = lastScanPayload.isLiveCapture ? 'none' : 'block';
            }
            sendAlertBtn.disabled = false;
            sendAlertBtn.innerHTML = '<i class="fas fa-paper-plane"></i> Notify Municipal Corp';
        }

        // Show badge
        const badge = document.getElementById('res-badge');
        if (data.demo_mode) {
            badge.innerText = `⚠ DEMO — ${data.category}`;
            badge.style.background = '#fef3c7';
            badge.style.color = '#92400e';
        } else {
            badge.innerText = data.category;
            badge.style.background = '';
            badge.style.color = '';
        }
        badge.style.display = 'inline-block';

        resultSection.style.display = 'block';
        resultSection.scrollIntoView({ behavior: 'smooth' });
    }

    // -- History Logging & Live Filter --
    const logFilterInput = document.querySelector('#dashboard .search-bar input');
    let cachedHistory = [];

    function renderHistoryRows(rows) {
        const body = document.getElementById('history-body');
        if (!body) return;
        body.innerHTML = '';
        if (rows.length === 0) {
            body.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:2rem; color:var(--text-muted);">No matching scans found. Start scanning to see logs!</td></tr>';
            return;
        }
        const fragment = document.createDocumentFragment();
        rows.forEach(item => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td style="font-weight:700;">${item.id}</td>
                <td class="text-muted">${item.location}</td>
                <td>${item.material}</td>
                <td style="color:var(--primary); font-weight:700;">${item.confidence}</td>
                <td class="text-muted">${item.timestamp}</td>
                <td><span class="status-badge status-valid">${item.status}</span></td>
            `;
            fragment.appendChild(tr);
        });
        body.appendChild(fragment);
    }

    if (logFilterInput) {
        logFilterInput.addEventListener('input', () => {
            const q = logFilterInput.value.trim().toLowerCase();
            if (!q) {
                renderHistoryRows(cachedHistory);
                return;
            }
            const filtered = cachedHistory.filter(item =>
                item.material.toLowerCase().includes(q) ||
                item.location.toLowerCase().includes(q) ||
                item.id.toLowerCase().includes(q) ||
                item.timestamp.toLowerCase().includes(q)
            );
            renderHistoryRows(filtered);
        });
    }

    async function fetchHistory() {
        try {
            const response = await fetch('/api/history');
            const data = await response.json();
            cachedHistory = Array.isArray(data) ? data : [];
            if (logFilterInput && logFilterInput.value.trim()) {
                logFilterInput.dispatchEvent(new Event('input'));
            } else {
                renderHistoryRows(cachedHistory);
            }
        } catch (err) {
            console.error('History fetch error:', err);
        }
    }

    // -- Municipal Waste Alert System (GPS, Geofence, Merge, SLA & Notifications) --
    const alertsSection = document.getElementById('municipal-alerts');
    const alertsListEl = document.getElementById('alerts-list');
    const sendAlertBtn = document.getElementById('send-alert-btn');
    const gpsPill = document.getElementById('gps-status-pill');
    const refreshGpsBtn = document.getElementById('refresh-gps-btn');
    let citizenGps = { lat: null, lng: null, acc: null };
    let cachedAlerts = [];
    let currentAlertFilter = 'All';
    let lastNotifCount = 0;

    function escapeHtml(str) {
        return String(str || '').replace(/[&<>"']/g, s => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[s]));
    }

    function haversineMeters(lat1, lon1, lat2, lon2) {
        const R = 6371000.0;
        const toRad = d => d * Math.PI / 180.0;
        const p1 = toRad(lat1), p2 = toRad(lat2);
        const dp = toRad(lat2 - lat1), dl = toRad(lon2 - lon1);
        const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
        return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    }

    function formatSlaCountdown(seconds, isEscalated, isPending) {
        if (!isPending) return '';
        if (isEscalated || seconds <= 0) {
            return '<span style="padding:0.18rem 0.55rem; border-radius:999px; font-size:0.74rem; font-weight:800; background:rgba(239,68,68,0.24); color:#f87171;"><i class="fas fa-triangle-exclamation"></i> OVERDUE · ESCALATED</span>';
        }
        const hrs = Math.floor(seconds / 3600);
        const mins = Math.floor((seconds % 3600) / 60);
        return `<span style="padding:0.18rem 0.55rem; border-radius:999px; font-size:0.74rem; font-weight:600; background:rgba(0,240,255,0.1); color:var(--primary);"><i class="fas fa-clock"></i> SLA: ${hrs}h ${mins}m left</span>`;
    }

    function getPriorityBadge(level, score) {
        const styles = {
            CRITICAL: 'background:rgba(239,68,68,0.22); color:#f87171;',
            HIGH:     'background:rgba(245,158,11,0.22); color:#fbbf24;',
            MEDIUM:   'background:rgba(56,189,248,0.18); color:#38bdf8;',
            LOW:      'background:rgba(148,163,184,0.18); color:#cbd5e1;',
        };
        const st = styles[level] || styles.LOW;
        return `<span style="padding:0.18rem 0.55rem; border-radius:999px; font-size:0.74rem; font-weight:700; ${st}">${escapeHtml(level)} (${score || 10})</span>`;
    }

    function refreshCitizenGps() {
        if (!navigator.geolocation) {
            if (gpsPill) gpsPill.innerHTML = '<i class="fas fa-exclamation-circle"></i> GPS unavailable';
            return;
        }
        if (gpsPill) gpsPill.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Locking GPS...';
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                citizenGps = {
                    lat: pos.coords.latitude,
                    lng: pos.coords.longitude,
                    acc: Math.round(pos.coords.accuracy || 0),
                };
                if (gpsPill) {
                    gpsPill.style.background = 'rgba(16,185,129,0.18)';
                    gpsPill.style.color = '#34d399';
                    gpsPill.innerHTML = `<i class="fas fa-location-dot"></i> GPS Locked (${citizenGps.lat.toFixed(4)}, ${citizenGps.lng.toFixed(4)} · ±${citizenGps.acc}m)`;
                }
            },
            () => {
                if (gpsPill) {
                    gpsPill.style.background = 'rgba(239,68,68,0.18)';
                    gpsPill.style.color = '#f87171';
                    gpsPill.innerHTML = '<i class="fas fa-location-crosshairs"></i> Allow GPS permission to report';
                }
            },
            { enableHighAccuracy: true, timeout: 10000, maximumAge: 15000 }
        );
    }

    if (refreshGpsBtn) {
        refreshGpsBtn.addEventListener('click', refreshCitizenGps);
    }
    if (gpsPill) {
        refreshCitizenGps();
    }

    function renderAlerts() {
        if (!alertsSection || !alertsListEl) return;
        const role = alertsSection.dataset.role || 'citizen';
        const filtered = currentAlertFilter === 'All'
            ? cachedAlerts
            : cachedAlerts.filter(a => a.status === currentAlertFilter);

        if (filtered.length === 0) {
            alertsListEl.innerHTML = role === 'municipal'
                ? '<p class="text-muted" style="text-align:center; padding:1.25rem;">No road waste alerts in this view right now.</p>'
                : '<p class="text-muted" style="text-align:center; padding:1.25rem;">No road waste alerts submitted yet. Snap a live photo above to notify the Municipal Corporation.</p>';
            return;
        }

        const fragment = document.createDocumentFragment();
        filtered.forEach(a => {
            const isPending = a.status === 'Pending';
            const card = document.createElement('div');
            const borderCol = (a.is_escalated && isPending) ? 'rgba(239,68,68,0.55)' : 'var(--border)';
            const bgCol = (a.is_escalated && isPending) ? 'rgba(239,68,68,0.06)' : 'rgba(255,255,255,0.03)';
            card.style.cssText = `display:grid; grid-template-columns:auto 1fr auto; gap:1rem; align-items:center; padding:1rem; border-radius:14px; border:1px solid ${borderCol}; background:${bgCol};`;

            const statusBadge = isPending
                ? '<span style="display:inline-block; padding:0.2rem 0.65rem; border-radius:999px; font-size:0.75rem; font-weight:700; background:rgba(245,158,11,0.18); color:#fbbf24;">Pending Pickup</span>'
                : '<span style="display:inline-block; padding:0.2rem 0.65rem; border-radius:999px; font-size:0.75rem; font-weight:700; background:rgba(16,185,129,0.18); color:#34d399;">Task Completed</span>';

            const mergedBadge = (a.report_count > 1)
                ? `<span style="padding:0.18rem 0.55rem; border-radius:999px; font-size:0.74rem; font-weight:700; background:rgba(168,85,247,0.22); color:#c084fc;"><i class="fas fa-layer-group"></i> ${a.report_count} merged</span>`
                : '';

            const photosHtml = a.after_image_url
                ? `<div style="display:flex; gap:0.4rem;">
                     <img src="${escapeHtml(a.image_url)}" title="Before" alt="Before" style="width:72px; height:72px; object-fit:cover; border-radius:10px; border:1px solid var(--border);">
                     <img src="${escapeHtml(a.after_image_url)}" title="After Cleanup" alt="After" style="width:72px; height:72px; object-fit:cover; border-radius:10px; border:2px solid #10b981;">
                   </div>`
                : `<img src="${escapeHtml(a.image_url)}" alt="${escapeHtml(a.material)}" style="width:88px; height:88px; object-fit:cover; border-radius:10px; border:1px solid var(--border);">`;

            const gpsText = (a.latitude !== null && a.longitude !== null)
                ? ` · <span style="color:var(--primary-dark);">${a.latitude.toFixed(5)}, ${a.longitude.toFixed(5)}</span>`
                : '';

            const actionHtml = (role === 'municipal' && isPending)
                ? `<button type="button" class="btn btn-primary open-complete-modal-btn" data-id="${a.id}" style="padding:0.55rem 0.95rem; font-size:0.84rem; white-space:nowrap;"><i class="fas fa-camera"></i> Verify &amp; Complete</button>`
                : (a.completed_at
                    ? `<div class="text-muted" style="font-size:0.78rem; text-align:right;">Cleaned ${escapeHtml(a.completed_at)}${a.completion_distance_m !== null ? `<br><span style="color:#34d399;">Geofence: ${a.completion_distance_m}m</span>` : ''}</div>`
                    : '');

            card.innerHTML = `
                ${photosHtml}
                <div style="min-width:0;">
                    <div style="display:flex; align-items:center; gap:0.45rem; flex-wrap:wrap; margin-bottom:0.35rem;">
                        <strong style="color:var(--primary);">${escapeHtml(a.code)}</strong>
                        <span class="category-badge" style="padding:0.15rem 0.55rem; font-size:0.74rem;">${escapeHtml(a.material)} (${escapeHtml(a.confidence)})</span>
                        ${getPriorityBadge(a.priority_level, a.priority_score)}
                        ${mergedBadge}
                        ${statusBadge}
                        ${formatSlaCountdown(a.seconds_remaining, a.is_escalated, isPending)}
                    </div>
                    <div style="font-weight:600; font-size:0.95rem; margin-bottom:0.2rem;"><i class="fas fa-location-dot" style="color:#fbbf24; margin-right:0.35rem;"></i>${escapeHtml(a.location)}${gpsText}</div>
                    ${a.description ? `<p class="text-muted" style="font-size:0.84rem; margin-bottom:0.25rem;">${escapeHtml(a.description)}</p>` : ''}
                    <div class="text-muted" style="font-size:0.78rem;">Reported by <strong>${escapeHtml(a.reporter)}</strong> · ${escapeHtml(a.created_at)}</div>
                </div>
                <div>${actionHtml}</div>
            `;
            fragment.appendChild(card);
        });
        alertsListEl.innerHTML = '';
        alertsListEl.appendChild(fragment);

        alertsListEl.querySelectorAll('.open-complete-modal-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                const targetAlert = cachedAlerts.find(x => String(x.id) === String(btn.dataset.id));
                if (targetAlert) openWorkerCompleteModal(targetAlert);
            });
        });
    }

    async function fetchAlerts() {
        if (!alertsSection) return;
        try {
            const res = await fetch('/api/alerts');
            if (!res.ok) return;
            const data = await res.json();
            cachedAlerts = Array.isArray(data.alerts) ? data.alerts : [];
            const pEl = document.getElementById('alerts-pending-pill');
            const cEl = document.getElementById('alerts-completed-pill');
            const eEl = document.getElementById('alerts-escalated-pill');
            const navBadge = document.getElementById('nav-alert-count');
            const trustPill = document.getElementById('nav-trust-score');
            if (pEl) pEl.textContent = `Pending: ${data.pending_count || 0}`;
            if (cEl) cEl.textContent = `Completed: ${data.completed_count || 0}`;
            if (eEl) {
                eEl.textContent = `Overdue: ${data.escalated_count || 0}`;
                eEl.style.display = (data.escalated_count > 0) ? 'inline-block' : 'none';
            }
            if (navBadge) {
                navBadge.textContent = data.pending_count || 0;
                navBadge.style.display = (data.pending_count > 0) ? 'inline-block' : 'none';
            }
            if (trustPill && data.trust_score !== undefined) {
                trustPill.innerHTML = `<i class="fas fa-shield-check"></i> Trust: ${data.trust_score}`;
                if (data.trust_score <= 40) {
                    trustPill.style.background = 'rgba(239,68,68,0.2)';
                    trustPill.style.color = '#f87171';
                } else if (data.trust_score < 75) {
                    trustPill.style.background = 'rgba(245,158,11,0.2)';
                    trustPill.style.color = '#fbbf24';
                } else {
                    trustPill.style.background = 'rgba(16,185,129,0.16)';
                    trustPill.style.color = '#34d399';
                }
            }
            renderAlerts();
        } catch (err) {
            console.error('Alerts fetch error:', err);
        }
    }

    async function fetchNotifications() {
        const box = document.getElementById('notifications-box');
        const listEl = document.getElementById('notifications-list');
        if (!box || !listEl) return;
        try {
            const res = await fetch('/api/notifications');
            if (!res.ok) return;
            const data = await res.json();
            const items = Array.isArray(data.notifications) ? data.notifications : [];
            if (items.length === 0) {
                box.style.display = 'none';
                return;
            }
            box.style.display = 'block';
            listEl.innerHTML = items.slice(0, 5).map(n => `
                <div style="display:flex; gap:0.75rem; align-items:center; padding:0.55rem; border-radius:10px; background:rgba(0,0,0,0.25); opacity:${n.is_read ? 0.72 : 1};">
                    ${n.after_image_url ? `<img src="${escapeHtml(n.after_image_url)}" alt="After Proof" style="width:52px; height:52px; object-fit:cover; border-radius:8px; border:1px solid #10b981;">` : ''}
                    <div style="min-width:0; flex:1;">
                        <div style="font-weight:700; font-size:0.86rem; color:#34d399;">${escapeHtml(n.title)}</div>
                        <div class="text-muted" style="font-size:0.8rem;">${escapeHtml(n.message)}</div>
                    </div>
                    <span class="text-muted" style="font-size:0.74rem; white-space:nowrap;">${escapeHtml(n.created_at)}</span>
                </div>
            `).join('');

            if (data.unread_count > lastNotifCount && 'Notification' in window && Notification.permission === 'granted') {
                const newest = items[0];
                new Notification(newest.title, { body: newest.message });
            }
            lastNotifCount = data.unread_count || 0;
        } catch (err) {
            console.error('Notifications fetch error:', err);
        }
    }

    const markNotifReadBtn = document.getElementById('mark-notif-read-btn');
    if (markNotifReadBtn) {
        markNotifReadBtn.addEventListener('click', async () => {
            await fetch('/api/notifications/read', { method: 'POST' });
            fetchNotifications();
        });
    }

    // -- Worker Geofenced 20m Live-Camera Completion Modal --
    const workerModal = document.getElementById('worker-complete-modal');
    const workerVideo = document.getElementById('worker-video');
    const workerCanvas = document.getElementById('worker-canvas');
    const workerGeoStatus = document.getElementById('worker-geofence-status');
    const workerSnapBtn = document.getElementById('worker-snap-complete-btn');
    const workerErrEl = document.getElementById('worker-complete-error');
    const closeWorkerModalBtn = document.getElementById('close-worker-modal');
    let workerModalState = { alert: null, nonce: null, stream: null, lat: null, lng: null, acc: null };

    function closeWorkerModal() {
        if (workerModalState.stream) {
            workerModalState.stream.getTracks().forEach(t => t.stop());
            workerModalState.stream = null;
        }
        if (workerVideo) workerVideo.srcObject = null;
        if (workerModal) workerModal.style.display = 'none';
    }

    if (closeWorkerModalBtn) closeWorkerModalBtn.addEventListener('click', closeWorkerModal);
    if (workerModal) {
        workerModal.addEventListener('click', (e) => { if (e.target === workerModal) closeWorkerModal(); });
    }

    async function openWorkerCompleteModal(targetAlert) {
        if (!workerModal) return;
        workerModalState = { alert: targetAlert, nonce: null, stream: null, lat: null, lng: null, acc: null };
        if (workerErrEl) workerErrEl.style.display = 'none';
        workerSnapBtn.disabled = true;
        workerSnapBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Waiting for Camera &amp; GPS...';
        workerModal.style.display = 'flex';

        try {
            const chRes = await fetch('/api/camera/challenge?purpose=complete');
            const chData = await chRes.json();
            workerModalState.nonce = chData.nonce;

            let stream;
            try {
                stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
            } catch (_) {
                stream = await navigator.mediaDevices.getUserMedia({ video: true });
            }
            workerModalState.stream = stream;
            workerVideo.srcObject = stream;
        } catch (err) {
            if (workerErrEl) {
                workerErrEl.textContent = 'Live camera access is required to capture the "After" cleanup photo.';
                workerErrEl.style.display = 'block';
            }
            return;
        }

        if (!navigator.geolocation) {
            workerGeoStatus.innerHTML = '<i class="fas fa-times-circle"></i> Browser GPS unavailable.';
            return;
        }

        workerGeoStatus.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Checking distance to waste site (must be ≤ 20m)...';
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                workerModalState.lat = pos.coords.latitude;
                workerModalState.lng = pos.coords.longitude;
                workerModalState.acc = Math.round(pos.coords.accuracy || 0);

                if (targetAlert.latitude !== null && targetAlert.longitude !== null) {
                    const dist = haversineMeters(workerModalState.lat, workerModalState.lng, targetAlert.latitude, targetAlert.longitude);
                    if (dist <= 20.0) {
                        workerGeoStatus.style.background = 'rgba(16,185,129,0.18)';
                        workerGeoStatus.style.color = '#34d399';
                        workerGeoStatus.innerHTML = `<i class="fas fa-check-circle"></i> ${dist.toFixed(1)}m from waste site — inside 20m geofence ✓`;
                        workerSnapBtn.disabled = false;
                        workerSnapBtn.innerHTML = '<i class="fas fa-check-circle"></i> Snap Live "After" Photo &amp; Mark Completed';
                    } else {
                        workerGeoStatus.style.background = 'rgba(239,68,68,0.18)';
                        workerGeoStatus.style.color = '#f87171';
                        workerGeoStatus.innerHTML = `<i class="fas fa-ban"></i> ${dist.toFixed(1)}m away — move within 20m of the site to unlock completion.`;
                        workerSnapBtn.disabled = true;
                        workerSnapBtn.innerHTML = `<i class="fas fa-lock"></i> Locked (${dist.toFixed(1)}m > 20m)`;
                    }
                } else {
                    workerGeoStatus.innerHTML = '<i class="fas fa-location-dot"></i> Worker GPS locked.';
                    workerSnapBtn.disabled = false;
                    workerSnapBtn.innerHTML = '<i class="fas fa-check-circle"></i> Snap Live "After" Photo &amp; Mark Completed';
                }
            },
            () => {
                if (targetAlert.latitude === null || targetAlert.longitude === null) {
                    workerGeoStatus.style.background = 'rgba(245,158,11,0.18)';
                    workerGeoStatus.style.color = '#fbbf24';
                    workerGeoStatus.innerHTML = '<i class="fas fa-info-circle"></i> Address-only ticket (no GPS pin). Snap live "After" photo to complete.';
                    workerSnapBtn.disabled = false;
                    workerSnapBtn.innerHTML = '<i class="fas fa-check-circle"></i> Snap Live "After" Photo &amp; Mark Completed';
                } else {
                    workerGeoStatus.style.background = 'rgba(239,68,68,0.18)';
                    workerGeoStatus.style.color = '#f87171';
                    workerGeoStatus.innerHTML = '<i class="fas fa-location-crosshairs"></i> Please allow GPS location access to verify you are on-site (within 20m).';
                }
            },
            { enableHighAccuracy: true, timeout: 10000, maximumAge: 5000 }
        );
    }

    if (workerSnapBtn) {
        workerSnapBtn.addEventListener('click', async () => {
            const { alert: targetAlert, nonce, lat, lng, acc } = workerModalState;
            if (!targetAlert || !nonce) return;
            if ((targetAlert.latitude !== null && targetAlert.longitude !== null) && (lat === null || lng === null)) return;

            workerSnapBtn.disabled = true;
            workerSnapBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Verifying &amp; Completing...';
            if (workerErrEl) workerErrEl.style.display = 'none';

            workerCanvas.width = workerVideo.videoWidth || 640;
            workerCanvas.height = workerVideo.videoHeight || 480;
            workerCanvas.getContext('2d').drawImage(workerVideo, 0, 0, workerCanvas.width, workerCanvas.height);
            const afterDataUrl = workerCanvas.toDataURL('image/jpeg', 0.88);

            const fd = new FormData();
            fd.append('capture_nonce', nonce);
            if (lat !== null && lng !== null) {
                fd.append('latitude', String(lat));
                fd.append('longitude', String(lng));
            }
            if (acc !== null) fd.append('accuracy_m', String(acc));
            fd.append('image_data', afterDataUrl);

            try {
                const res = await fetch(`/api/alerts/${targetAlert.id}/complete`, { method: 'POST', body: fd });
                const data = await res.json();
                if (data.success) {
                    closeWorkerModal();
                    await fetchAlerts();
                    if (typeof loadDashboardStats === 'function') loadDashboardStats();
                } else {
                    if (workerErrEl) {
                        workerErrEl.textContent = data.error || 'Completion rejected.';
                        workerErrEl.style.display = 'block';
                    }
                    workerSnapBtn.disabled = false;
                    workerSnapBtn.innerHTML = '<i class="fas fa-check-circle"></i> Retry Snap &amp; Complete';
                }
            } catch (err) {
                if (workerErrEl) {
                    workerErrEl.textContent = 'Network error during completion.';
                    workerErrEl.style.display = 'block';
                }
                workerSnapBtn.disabled = false;
            }
        });
    }

    if (sendAlertBtn) {
        sendAlertBtn.addEventListener('click', async () => {
            const locInput = document.getElementById('alert-location');
            const noteInput = document.getElementById('alert-note');
            const critCheckbox = document.getElementById('alert-critical-zone');
            const fb = document.getElementById('alert-feedback');
            const locationVal = (locInput?.value || '').trim();

            if (!lastScanPayload.file && !lastScanPayload.dataUrl) {
                if (fb) {
                    fb.textContent = 'Please upload or capture a waste photo first.';
                    fb.style.color = '#f87171';
                    fb.style.display = 'block';
                }
                return;
            }

            if (citizenGps.lat === null && navigator.geolocation) {
                await new Promise((resolve) => {
                    navigator.geolocation.getCurrentPosition(
                        (pos) => {
                            citizenGps = {
                                lat: pos.coords.latitude,
                                lng: pos.coords.longitude,
                                acc: Math.round(pos.coords.accuracy || 0),
                            };
                            resolve();
                        },
                        () => resolve(),
                        { enableHighAccuracy: true, timeout: 2500, maximumAge: 15000 }
                    );
                });
            }

            if (citizenGps.lat === null && !locationVal) {
                if (fb) {
                    fb.textContent = 'Please enter the road/street address or enable GPS location.';
                    fb.style.color = '#fbbf24';
                    fb.style.display = 'block';
                }
                locInput?.focus();
                return;
            }

            if ('Notification' in window && Notification.permission === 'default') {
                Notification.requestPermission().catch(() => {});
            }

            sendAlertBtn.disabled = true;
            sendAlertBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Verifying &amp; Sending...';

            const fd = new FormData();
            fd.append('location', locationVal);
            fd.append('description', (noteInput?.value || '').trim());
            fd.append('is_critical_zone', critCheckbox?.checked ? '1' : '0');
            if (citizenGps.lat !== null && citizenGps.lng !== null) {
                fd.append('latitude', String(citizenGps.lat));
                fd.append('longitude', String(citizenGps.lng));
            }
            if (citizenGps.acc !== null) fd.append('accuracy_m', String(citizenGps.acc));

            if (lastScanPayload.isLiveCapture && lastScanPayload.captureNonce && lastScanPayload.dataUrl) {
                fd.append('source', 'live');
                fd.append('capture_nonce', lastScanPayload.captureNonce);
                fd.append('image_data', lastScanPayload.dataUrl);
            } else if (lastScanPayload.file) {
                fd.append('source', 'upload');
                fd.append('image', lastScanPayload.file);
            } else {
                fd.append('source', 'upload');
                fd.append('image_data', lastScanPayload.dataUrl);
            }

            try {
                const res = await fetch('/api/alerts', { method: 'POST', body: fd });
                const data = await res.json();
                if (data.success) {
                    if (fb) {
                        fb.textContent = data.merged
                            ? `Merged into nearby ${data.alert.code} (${data.merge_distance_m}m away) — Priority boosted to ${data.alert.priority_level} (${data.alert.report_count} reports)!`
                            : `Alert ${data.alert.code} sent (${data.alert.priority_level} priority, 24h SLA started)!`;
                        fb.style.color = '#34d399';
                        fb.style.display = 'block';
                    }
                    lastScanPayload.captureNonce = null;
                    sendAlertBtn.innerHTML = '<i class="fas fa-check"></i> Notified';
                    if (locInput) locInput.value = '';
                    if (noteInput) noteInput.value = '';
                    if (critCheckbox) critCheckbox.checked = false;
                    await fetchAlerts();
                } else {
                    if (data.account_blocked) {
                        alert(data.error || 'Account suspended due to spam uploads.');
                        location.reload();
                        return;
                    }
                    if (fb) {
                        fb.textContent = data.error || 'Failed to send alert.';
                        fb.style.color = '#f87171';
                        fb.style.display = 'block';
                    }
                    if (data.trust_score !== undefined) {
                        fetchAlerts();
                    }
                    sendAlertBtn.disabled = false;
                    sendAlertBtn.innerHTML = '<i class="fas fa-paper-plane"></i> Notify Municipal Corp';
                }
            } catch (err) {
                if (fb) {
                    fb.textContent = 'Connection error while sending alert.';
                    fb.style.color = '#f87171';
                    fb.style.display = 'block';
                }
                sendAlertBtn.disabled = false;
                sendAlertBtn.innerHTML = '<i class="fas fa-paper-plane"></i> Notify Municipal Corp';
            }
        });
    }

    document.querySelectorAll('.alert-filter-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('.alert-filter-btn').forEach(b => {
                b.classList.remove('active');
                b.style.borderColor = '';
                b.style.color = '';
            });
            btn.classList.add('active');
            btn.style.borderColor = 'var(--primary)';
            btn.style.color = 'var(--primary)';
            currentAlertFilter = btn.dataset.filter || 'All';
            renderAlerts();
        });
    });

    // -- Municipal Admin Employee ID Management --
    const toggleEmpBtn = document.getElementById('toggle-employee-form');
    const empCreateForm = document.getElementById('employee-create-form');
    const empListEl = document.getElementById('employee-list');
    const empMsgEl = document.getElementById('employee-admin-msg');

    async function fetchEmployees() {
        if (!empListEl) return;
        try {
            const res = await fetch('/api/admin/employees');
            if (!res.ok) return;
            const data = await res.json();
            empListEl.innerHTML = (data.employees || []).map(w => `
                <div style="display:inline-flex; align-items:center; gap:0.45rem; padding:0.3rem 0.65rem; border-radius:999px; border:1px solid var(--border); font-size:0.78rem; background:rgba(255,255,255,0.03);">
                    <i class="fas fa-id-badge" style="color:var(--secondary);"></i>
                    <strong>${escapeHtml(w.employee_id || w.username)}</strong>
                    <span class="text-muted">(${escapeHtml(w.username)})</span>
                    ${w.device_bound ? `<button type="button" class="reset-emp-device" data-id="${w.id}" title="Unbind lost phone" style="background:none;border:none;color:#fbbf24;cursor:pointer;font-size:0.74rem;"><i class="fas fa-link-slash"></i></button>` : ''}
                </div>
            `).join('');
            empListEl.querySelectorAll('.reset-emp-device').forEach(btn => {
                btn.addEventListener('click', async () => {
                    await fetch(`/api/admin/employees/${btn.dataset.id}/reset-device`, { method: 'POST' });
                    fetchEmployees();
                });
            });
        } catch (err) {}
    }

    if (toggleEmpBtn && empCreateForm) {
        toggleEmpBtn.addEventListener('click', () => {
            empCreateForm.style.display = empCreateForm.style.display === 'none' ? 'grid' : 'none';
        });
    }

    if (empCreateForm) {
        empCreateForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            if (empMsgEl) empMsgEl.style.display = 'none';
            const employee_id = document.getElementById('new-emp-id').value.trim();
            const username = document.getElementById('new-emp-name').value.trim();
            const password = document.getElementById('new-emp-pass').value;
            const res = await fetch('/api/admin/employees', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ employee_id, username, password }),
            });
            const data = await res.json();
            if (empMsgEl) {
                empMsgEl.textContent = data.success ? `Worker ${employee_id} created.` : (data.error || 'Error creating worker.');
                empMsgEl.style.color = data.success ? '#34d399' : '#f87171';
                empMsgEl.style.display = 'block';
            }
            if (data.success) {
                empCreateForm.reset();
                fetchEmployees();
            }
        });
    }

    // Initial load
    fetchHistory();
    if (alertsSection) {
        fetchAlerts();
        fetchNotifications();
        if (alertsSection.dataset.role === 'municipal') {
            fetchEmployees();
        }
        setInterval(() => {
            if (document.visibilityState === 'visible') {
                fetchAlerts();
                fetchNotifications();
            }
        }, 15000);
    }

    // -- 3D Globe Animation (retired in modern UI; guarded safely if container is absent) --
    function initGlobe() {
        const container = document.getElementById('globe-3d');
        if (!container || typeof THREE === 'undefined') return;

        const scene = new THREE.Scene();
        const camera = new THREE.PerspectiveCamera(75, container.clientWidth / container.clientHeight, 0.1, 1000);
        const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
        
        renderer.setSize(container.clientWidth, container.clientHeight);
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
        container.appendChild(renderer.domElement);

        // Core Sphere
        const geometry = new THREE.SphereGeometry(2, 32, 32);
        
        // Realistic Organic Texture (Sustainable Earth)
        const textureLoader = new THREE.TextureLoader();
        const earthTexture = textureLoader.load('/static/images/earth_texture.png');
        
        const material = new THREE.MeshPhongMaterial({
            map: earthTexture,
            shininess: 5,
            bumpMap: earthTexture,
            bumpScale: 0.05
        });

        const globe = new THREE.Mesh(geometry, material);
        scene.add(globe);

        // Atmosphere Glow
        const atmosphereGeo = new THREE.SphereGeometry(2.1, 32, 32);
        const atmosphereMat = new THREE.MeshPhongMaterial({
            color: 0x10b981,
            transparent: true,
            opacity: 0.15,
            side: THREE.BackSide
        });
        const atmosphere = new THREE.Mesh(atmosphereGeo, atmosphereMat);
        scene.add(atmosphere);

        // Inner core (optional darkening)
        const innerGeo = new THREE.SphereGeometry(1.98, 32, 32);
        const innerMat = new THREE.MeshBasicMaterial({ color: 0x011627 });
        const innerGlobe = new THREE.Mesh(innerGeo, innerMat);
        scene.add(innerGlobe);

        // Lights
        const ambientLight = new THREE.AmbientLight(0xffffff, 0.5);
        scene.add(ambientLight);

        const pointLight = new THREE.PointLight(0xffffff, 1);
        pointLight.position.set(5, 5, 5);
        scene.add(pointLight);

        camera.position.z = 5;

        // Interactive mouse rotation variables
        let isDragging = false;
        let previousMouseX = 0;
        let previousMouseY = 0;

        container.addEventListener('mousedown', (e) => { isDragging = true; });
        window.addEventListener('mouseup', () => { isDragging = false; });
        
        window.addEventListener('mousemove', (e) => {
            if (isDragging) {
                const deltaX = e.clientX - previousMouseX;
                const deltaY = e.clientY - previousMouseY;
                globe.rotation.y += deltaX * 0.01;
                globe.rotation.x += deltaY * 0.01;
                innerGlobe.rotation.y += deltaX * 0.01;
            }
            previousMouseX = e.clientX;
            previousMouseY = e.clientY;
        });

        // Animation loop
        function animate() {
            requestAnimationFrame(animate);
            
            // Auto rotation
            if (!isDragging) {
                globe.rotation.y += 0.003;
                innerGlobe.rotation.y += 0.001;
            }
            
            renderer.render(scene, camera);
        }

        animate();

        // Handle Resize
        window.addEventListener('resize', () => {
            camera.aspect = container.clientWidth / container.clientHeight;
            camera.updateProjectionMatrix();
            renderer.setSize(container.clientWidth, container.clientHeight);
        });
    }
});

// -- Account role switcher (global, called from HTML onclick) --
function selectAuthRole(role) {
    const roleInput = document.getElementById('auth-role');
    const citizenBtn = document.getElementById('role-citizen');
    const muniBtn = document.getElementById('role-municipal');
    const tabSignup = document.getElementById('tab-signup');
    const noSignupNote = document.getElementById('municipal-no-signup-note');
    const loginUserLabel = document.getElementById('login-user-label');
    const loginUserInput = document.getElementById('login-user');
    if (roleInput) roleInput.value = role;

    if (role === 'municipal') {
        muniBtn.style.borderColor = 'var(--secondary)';
        muniBtn.style.background = 'rgba(16,185,129,0.14)';
        muniBtn.style.color = 'var(--secondary)';
        muniBtn.style.fontWeight = '700';

        citizenBtn.style.borderColor = 'var(--border)';
        citizenBtn.style.background = 'transparent';
        citizenBtn.style.color = 'var(--text-muted)';
        citizenBtn.style.fontWeight = '600';

        if (tabSignup) tabSignup.style.display = 'none';
        if (noSignupNote) noSignupNote.style.display = 'block';
        if (loginUserLabel) loginUserLabel.textContent = 'Employee ID / Username';
        if (loginUserInput) loginUserInput.placeholder = 'Enter Employee ID (e.g. EMP-1001)';
        switchAuthTab('login');
    } else {
        citizenBtn.style.borderColor = 'var(--primary)';
        citizenBtn.style.background = 'rgba(16,224,155,0.12)';
        citizenBtn.style.color = 'var(--primary)';
        citizenBtn.style.fontWeight = '700';

        muniBtn.style.borderColor = 'var(--border)';
        muniBtn.style.background = 'transparent';
        muniBtn.style.color = 'var(--text-muted)';
        muniBtn.style.fontWeight = '600';

        if (tabSignup) tabSignup.style.display = 'block';
        if (noSignupNote) noSignupNote.style.display = 'none';
        if (loginUserLabel) loginUserLabel.textContent = 'Username';
        if (loginUserInput) loginUserInput.placeholder = 'Enter username';
    }
}

// -- Tab switcher (global, called from HTML onclick) --
function switchAuthTab(tab) {
    const formLogin  = document.getElementById('form-login');
    const formSignup = document.getElementById('form-signup');
    const tabLogin   = document.getElementById('tab-login');
    const tabSignup  = document.getElementById('tab-signup');

    if (tab === 'login') {
        formLogin.style.display  = 'block';
        formSignup.style.display = 'none';
        tabLogin.style.color     = 'var(--primary)';
        tabLogin.style.borderBottomColor  = 'var(--primary)';
        tabSignup.style.color    = 'var(--text-muted)';
        tabSignup.style.borderBottomColor = 'transparent';
    } else {
        formLogin.style.display  = 'none';
        formSignup.style.display = 'block';
        tabSignup.style.color    = 'var(--primary)';
        tabSignup.style.borderBottomColor  = 'var(--primary)';
        tabLogin.style.color     = 'var(--text-muted)';
        tabLogin.style.borderBottomColor   = 'transparent';
    }
}
