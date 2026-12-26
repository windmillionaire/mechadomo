// Pure Web Crypto RFC 8291 (aes128gcm) + RFC 8292 (VAPID ES256) Web Push implementation
// Zero external runtime dependencies — runs natively on Cloudflare Workers & modern Node.

const textEncoder = new TextEncoder();

export interface WebPushNotificationPayload {
	title: string;
	body: string;
	url: string;
	tag: string;
	app_key: string;
	rule_id: string;
	icon?: string;
	badge?: string;
}

export function base64UrlEncode(bytes: Uint8Array): string {
	let binary = "";
	for (let i = 0; i < bytes.length; i += 1) {
		binary += String.fromCharCode(bytes[i]);
	}
	return btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replaceAll(/=+$/g, "");
}

export function base64UrlDecode(input: string): Uint8Array {
	const cleaned = input.trim().replaceAll("-", "+").replaceAll("_", "/");
	const padLen = (4 - (cleaned.length % 4)) % 4;
	const padded = cleaned + "=".repeat(padLen);
	const binary = atob(padded);
	const out = new Uint8Array(binary.length);
	for (let i = 0; i < binary.length; i += 1) {
		out[i] = binary.charCodeAt(i);
	}
	return out;
}

function concatBytes(...chunks: Array<Uint8Array>): Uint8Array {
	let total = 0;
	for (const c of chunks) {
		total += c.length;
	}
	const out = new Uint8Array(total);
	let offset = 0;
	for (const c of chunks) {
		out.set(c, offset);
		offset += c.length;
	}
	return out;
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
	const copy = new Uint8Array(bytes.byteLength);
	copy.set(bytes);
	return copy.buffer;
}

function isCryptoKeyPair(val: CryptoKey | CryptoKeyPair): val is CryptoKeyPair {
	return "privateKey" in val && "publicKey" in val;
}

function isArrayBuffer(val: ArrayBuffer | JsonWebKey): val is ArrayBuffer {
	return "byteLength" in val;
}

export async function exportRawKeyBytes(key: CryptoKey): Promise<Uint8Array> {
	const exported = await crypto.subtle.exportKey("raw", key);
	if (!isArrayBuffer(exported)) {
		throw new Error("Expected raw ArrayBuffer key export.");
	}
	return new Uint8Array(exported);
}

async function hmacSha256(keyBytes: Uint8Array, data: Uint8Array): Promise<Uint8Array> {
	const key = await crypto.subtle.importKey(
		"raw",
		toArrayBuffer(keyBytes),
		{ name: "HMAC", hash: "SHA-256" },
		false,
		["sign"],
	);
	const sig = await crypto.subtle.sign("HMAC", key, toArrayBuffer(data));
	return new Uint8Array(sig);
}

async function hkdfExtract(salt: Uint8Array, ikm: Uint8Array): Promise<Uint8Array> {
	return hmacSha256(salt, ikm);
}

async function hkdfExpand(prk: Uint8Array, info: Uint8Array, length: number): Promise<Uint8Array> {
	if (length <= 0 || length > 32) {
		throw new Error(`Unsupported HKDF length: ${length}`);
	}
	const input = concatBytes(info, new Uint8Array([0x01]));
	const block = await hmacSha256(prk, input);
	return block.slice(0, length);
}

export interface EncryptOverrides {
	salt: Uint8Array;
	asKeyPair: CryptoKeyPair;
	recordSize?: number;
}

/**
 * Encrypts a UTF-8 push payload per RFC 8291 (aes128gcm content encoding).
 */
export async function encryptWebPushPayload(
	payloadBytes: Uint8Array,
	p256dhBase64Url: string,
	authBase64Url: string,
	overrides?: EncryptOverrides,
): Promise<Uint8Array> {
	const uaPublic = base64UrlDecode(p256dhBase64Url);
	if (uaPublic.length !== 65 || uaPublic[0] !== 0x04) {
		throw new Error("Invalid subscription p256dh key (expected 65-byte uncompressed P-256 point).");
	}
	const authSecret = base64UrlDecode(authBase64Url);
	if (authSecret.length !== 16) {
		throw new Error("Invalid subscription auth secret (expected 16 bytes).");
	}

	const uaPublicKey = await crypto.subtle.importKey(
		"raw",
		toArrayBuffer(uaPublic),
		{ name: "ECDH", namedCurve: "P-256" },
		true,
		[],
	);

	let asKeyPair: CryptoKeyPair;
	if (overrides?.asKeyPair) {
		asKeyPair = overrides.asKeyPair;
	} else {
		const generated = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, [
			"deriveBits",
		]);
		if (!isCryptoKeyPair(generated)) {
			throw new Error("Expected ECDH CryptoKeyPair.");
		}
		asKeyPair = generated;
	}

	const asPublic = await exportRawKeyBytes(asKeyPair.publicKey);
	const ecdhParams: SubtleCryptoDeriveKeyAlgorithm & { public: CryptoKey } = {
		name: "ECDH",
		public: uaPublicKey,
	};
	const ecdhSecret = new Uint8Array(
		await crypto.subtle.deriveBits(ecdhParams, asKeyPair.privateKey, 256),
	);

	const salt = overrides?.salt ?? crypto.getRandomValues(new Uint8Array(16));
	if (salt.length !== 16) {
		throw new Error("Salt must be 16 bytes.");
	}

	// RFC 8291 §3.3 Key Derivation
	const keyInfo = concatBytes(textEncoder.encode("WebPush: info\0"), uaPublic, asPublic);
	const prkKey = await hkdfExtract(authSecret, ecdhSecret);
	const ikm = await hkdfExpand(prkKey, keyInfo, 32);

	const prk = await hkdfExtract(salt, ikm);
	const cek = await hkdfExpand(prk, textEncoder.encode("Content-Encoding: aes128gcm\0"), 16);
	const nonce = await hkdfExpand(prk, textEncoder.encode("Content-Encoding: nonce\0"), 12);

	// RFC 8188 / RFC 8291 record: plaintext || 0x02 (final delimiter)
	const plaintext = concatBytes(payloadBytes, new Uint8Array([0x02]));
	const aesKey = await crypto.subtle.importKey(
		"raw",
		toArrayBuffer(cek),
		{ name: "AES-GCM" },
		false,
		["encrypt"],
	);
	const ciphertext = new Uint8Array(
		await crypto.subtle.encrypt(
			{ name: "AES-GCM", iv: toArrayBuffer(nonce), tagLength: 128 },
			aesKey,
			toArrayBuffer(plaintext),
		),
	);

	const recordSize = overrides?.recordSize ?? Math.max(4096, plaintext.length + 17);
	const header = new Uint8Array(16 + 4 + 1 + asPublic.length);
	header.set(salt, 0);
	const view = new DataView(header.buffer);
	view.setUint32(16, recordSize, false);
	header[20] = asPublic.length;
	header.set(asPublic, 21);

	return concatBytes(header, ciphertext);
}

/**
 * Creates a RFC 8292 VAPID Authorization header (`vapid t=<jwt>, k=<pub>`).
 */
export async function createVapidAuthHeader(options: {
	endpoint: string;
	subject: string;
	vapidPublicKey: string;
	vapidPrivateKey: string;
	nowSec?: number;
	ttlSec?: number;
}): Promise<string> {
	const parsed = new URL(options.endpoint);
	const aud = parsed.origin;
	const nowSec = options.nowSec ?? Math.floor(Date.now() / 1000);
	const exp = nowSec + Math.min(20 * 3600, Math.max(300, options.ttlSec ?? 12 * 3600));

	const pubBytes = base64UrlDecode(options.vapidPublicKey);
	if (pubBytes.length !== 65 || pubBytes[0] !== 0x04) {
		throw new Error("Invalid VAPID_PUBLIC_KEY (expected 65-byte uncompressed P-256 key).");
	}
	const privBytes = base64UrlDecode(options.vapidPrivateKey);
	if (privBytes.length !== 32) {
		throw new Error("Invalid VAPID_PRIVATE_KEY (expected 32-byte raw P-256 scalar).");
	}

	const signingKey = await crypto.subtle.importKey(
		"jwk",
		{
			kty: "EC",
			crv: "P-256",
			x: base64UrlEncode(pubBytes.slice(1, 33)),
			y: base64UrlEncode(pubBytes.slice(33, 65)),
			d: base64UrlEncode(privBytes),
			ext: false,
		},
		{ name: "ECDSA", namedCurve: "P-256" },
		false,
		["sign"],
	);

	const headerB64 = base64UrlEncode(
		textEncoder.encode(JSON.stringify({ typ: "JWT", alg: "ES256" })),
	);
	const claimsB64 = base64UrlEncode(
		textEncoder.encode(
			JSON.stringify({
				aud,
				exp,
				sub: options.subject,
			}),
		),
	);
	const signingInput = `${headerB64}.${claimsB64}`;
	const sig = new Uint8Array(
		await crypto.subtle.sign(
			{ name: "ECDSA", hash: "SHA-256" },
			signingKey,
			toArrayBuffer(textEncoder.encode(signingInput)),
		),
	);
	const jwt = `${signingInput}.${base64UrlEncode(sig)}`;
	return `vapid t=${jwt}, k=${base64UrlEncode(pubBytes)}`;
}

export interface WebPushSendResult {
	ok: boolean;
	status: number;
	expired: boolean;
	error?: string;
}

export async function sendWebPush(options: {
	endpoint: string;
	p256dh: string;
	auth: string;
	payload: WebPushNotificationPayload;
	vapidPublicKey: string;
	vapidPrivateKey: string;
	vapidSubject: string;
	ttlSeconds?: number;
	urgency?: "very-low" | "low" | "normal" | "high";
	topic?: string;
}): Promise<WebPushSendResult> {
	const bodyBytes = await encryptWebPushPayload(
		textEncoder.encode(JSON.stringify(options.payload)),
		options.p256dh,
		options.auth,
	);
	const authHeader = await createVapidAuthHeader({
		endpoint: options.endpoint,
		subject: options.vapidSubject,
		vapidPublicKey: options.vapidPublicKey,
		vapidPrivateKey: options.vapidPrivateKey,
	});

	const headers: Record<string, string> = {
		Authorization: authHeader,
		"Content-Encoding": "aes128gcm",
		"Content-Type": "application/octet-stream",
		TTL: String(options.ttlSeconds ?? 3600),
		Urgency: options.urgency ?? "normal",
	};
	if (options.topic) {
		headers.Topic = options.topic.slice(0, 32).replaceAll(/[^a-zA-Z0-9_-]/g, "");
	}

	const resp = await fetch(options.endpoint, {
		method: "POST",
		headers,
		body: toArrayBuffer(bodyBytes),
	});

	if (resp.status >= 200 && resp.status < 300) {
		return { ok: true, status: resp.status, expired: false };
	}
	const errText = (await resp.text().catch(() => "")).trim().slice(0, 200);
	return {
		ok: false,
		status: resp.status,
		expired: resp.status === 404 || resp.status === 410,
		error: errText || `Push service returned HTTP ${resp.status}`,
	};
}
