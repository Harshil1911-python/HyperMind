"""OAuth2 Authorization Server routes for HyperMind (Claude MCP)."""
from __future__ import annotations
import base64
import hashlib
import json
import secrets
import time
import urllib.parse
from flask import request, jsonify, session, redirect, url_for

def _hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()

def register(app, helpers):
    """helpers: get_db, now, public_base, OAUTH_CLIENT_ID, dashboard_logged_in, hash_token"""
    get_db = helpers["get_db"]
    now = helpers["now"]
    public_base = helpers["public_base"]
    OAUTH_CLIENT_ID = helpers["OAUTH_CLIENT_ID"]
    dashboard_logged_in = helpers["dashboard_logged_in"]
    hash_token = helpers.get("hash_token", _hash)

    def pkce_valid(verifier, challenge, method):
        if not challenge:
            return True
        method = (method or "S256").upper()
        if method == "S256":
            dig = hashlib.sha256(verifier.encode("ascii")).digest()
            calc = base64.urlsafe_b64encode(dig).decode("ascii").rstrip("=")
            return secrets.compare_digest(calc, challenge)
        return secrets.compare_digest(verifier or "", challenge or "")

    @app.route("/.well-known/oauth-authorization-server")
    @app.route("/.well-known/oauth-authorization-server/mcp")
    def oauth_as_metadata():
        base = public_base()
        return jsonify({
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "registration_endpoint": f"{base}/oauth/register",
            "scopes_supported": ["mcp"],
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "client_credentials"],
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            "code_challenge_methods_supported": ["S256", "plain"],
        })

    @app.route("/.well-known/oauth-protected-resource")
    @app.route("/.well-known/oauth-protected-resource/mcp")
    def oauth_resource_metadata():
        base = public_base()
        return jsonify({
            "resource": f"{base}/mcp",
            "authorization_servers": [base],
            "scopes_supported": ["mcp"],
            "bearer_methods_supported": ["header"],
        })

    @app.route("/oauth/register", methods=["POST"])
    def oauth_register():
        data = request.get_json(force=True, silent=True) or {}
        client_id = "hm_" + secrets.token_urlsafe(16)
        client_secret = secrets.token_urlsafe(32)
        redirect_uris = data.get("redirect_uris") or []
        name = data.get("client_name") or "MCP Client"
        conn = get_db()
        conn.execute(
            "INSERT INTO oauth_clients (client_id, client_secret_hash, client_name, redirect_uris, created_at) VALUES (?,?,?,?,?)",
            (client_id, hash_token(client_secret), name, json.dumps(redirect_uris), now()),
        )
        conn.commit()
        conn.close()
        return jsonify({
            "client_id": client_id, "client_secret": client_secret, "client_name": name,
            "redirect_uris": redirect_uris,
            "grant_types": ["authorization_code", "client_credentials"],
            "token_endpoint_auth_method": "client_secret_post",
        }), 201

    @app.route("/oauth/authorize", methods=["GET", "POST"])
    def oauth_authorize():
        args = request.values
        client_id = args.get("client_id") or OAUTH_CLIENT_ID
        redirect_uri = args.get("redirect_uri") or ""
        state = args.get("state") or ""
        scope = args.get("scope") or "mcp"
        code_challenge = args.get("code_challenge") or ""
        code_challenge_method = args.get("code_challenge_method") or "S256"
        if (args.get("response_type") or "code") != "code":
            return jsonify({"error": "unsupported_response_type"}), 400
        if not dashboard_logged_in():
            session["oauth_next"] = request.full_path
            return redirect(url_for("login_page"))
        if request.method == "GET" and args.get("auto") != "1":
            return f"""<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Authorize</title>
<link rel=\"stylesheet\" href=\"/static/css/style.css\"></head>
<body class=\"auth-body\"><div class=\"auth-shell\" style=\"max-width:480px;grid-template-columns:1fr\">
<div class=\"auth-panel\"><div class=\"auth-brand\"><div class=\"auth-mark\">HM</div>
<div><div class=\"auth-title\">Authorize access</div>
<div class=\"auth-sub\">Allow this client to use HyperMind MCP</div></div></div>
<p class=\"auth-hint\">Client: <code>{client_id}</code></p>
<form method=\"post\" action=\"/oauth/authorize\">
<input type=\"hidden\" name=\"client_id\" value=\"{client_id}\"/>
<input type=\"hidden\" name=\"redirect_uri\" value=\"{redirect_uri}\"/>
<input type=\"hidden\" name=\"state\" value=\"{state}\"/>
<input type=\"hidden\" name=\"scope\" value=\"{scope}\"/>
<input type=\"hidden\" name=\"code_challenge\" value=\"{code_challenge}\"/>
<input type=\"hidden\" name=\"code_challenge_method\" value=\"{code_challenge_method}\"/>
<input type=\"hidden\" name=\"response_type\" value=\"code\"/>
<button class=\"btn btn-solid\" style=\"width:100%;padding:12px\" type=\"submit\">Allow</button>
</form></div></div></body></html>"""
        code = secrets.token_urlsafe(32)
        conn = get_db()
        row = conn.execute("SELECT client_id FROM oauth_clients WHERE client_id = ?", (client_id,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO oauth_clients (client_id, client_secret_hash, client_name, redirect_uris, created_at) VALUES (?,?,?,?,?)",
                (client_id, "", client_id, json.dumps([redirect_uri] if redirect_uri else []), now()),
            )
        conn.execute(
            "INSERT INTO oauth_codes (code, client_id, redirect_uri, code_challenge, code_challenge_method, scope, expires_at, used) VALUES (?,?,?,?,?,?,?,0)",
            (code, client_id, redirect_uri, code_challenge, code_challenge_method, scope, now() + 600),
        )
        conn.commit()
        conn.close()
        if redirect_uri:
            sep = "&" if "?" in redirect_uri else "?"
            url = f"{redirect_uri}{sep}code={urllib.parse.quote(code)}"
            if state:
                url += f"&state={urllib.parse.quote(state)}"
            return redirect(url)
        return jsonify({"code": code, "state": state})

    @app.route("/oauth/token", methods=["POST"])
    def oauth_token():
        data = request.form.to_dict() if request.form else {}
        if not data:
            data = request.get_json(force=True, silent=True) or {}
        grant_type = data.get("grant_type") or "authorization_code"
        client_id = data.get("client_id") or OAUTH_CLIENT_ID
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode()
                cid, _csec = decoded.split(":", 1)
                client_id = client_id or cid
            except Exception:
                pass
        conn = get_db()
        if grant_type == "client_credentials":
            access = "hm_oa_" + secrets.token_urlsafe(32)
            expires_in = 3600 * 24 * 30
            conn.execute(
                "INSERT INTO oauth_access_tokens (token_hash, token_prefix, client_id, scope, expires_at, created_at, revoked) VALUES (?,?,?,?,?,?,0)",
                (hash_token(access), access[:16] + "…", client_id, data.get("scope") or "mcp", now() + expires_in, now()),
            )
            conn.commit()
            conn.close()
            return jsonify({"access_token": access, "token_type": "Bearer", "expires_in": expires_in, "scope": "mcp"})
        if grant_type == "authorization_code":
            code = data.get("code") or ""
            code_verifier = data.get("code_verifier") or ""
            row = conn.execute(
                "SELECT * FROM oauth_codes WHERE code = ? AND used = 0 AND expires_at > ?",
                (code, now()),
            ).fetchone()
            if not row:
                conn.close()
                return jsonify({"error": "invalid_grant"}), 400
            if row["code_challenge"] and not pkce_valid(code_verifier, row["code_challenge"], row["code_challenge_method"]):
                conn.close()
                return jsonify({"error": "invalid_grant"}), 400
            conn.execute("UPDATE oauth_codes SET used = 1 WHERE code = ?", (code,))
            access = "hm_oa_" + secrets.token_urlsafe(32)
            expires_in = 3600 * 24 * 30
            conn.execute(
                "INSERT INTO oauth_access_tokens (token_hash, token_prefix, client_id, scope, expires_at, created_at, revoked) VALUES (?,?,?,?,?,?,0)",
                (hash_token(access), access[:16] + "…", row["client_id"], row["scope"] or "mcp", now() + expires_in, now()),
            )
            conn.commit()
            conn.close()
            return jsonify({"access_token": access, "token_type": "Bearer", "expires_in": expires_in, "scope": "mcp"})
        conn.close()
        return jsonify({"error": "unsupported_grant_type"}), 400
