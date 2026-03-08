import azure.functions as func
import logging
import json
import base64
import os
import urllib.request
import urllib.error

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
ALLOWED_REPOS = {
    "hirerad-frontend": {
        "owner": "csharptek",
        "repo":  "hirerad-frontend",
        "allowed_paths": ["src/App.jsx"]
    },
    "hirerad-backend": {
        "owner": "csharptek",
        "repo":  "hirerad-backend",
        "allowed_paths": ["server.js"]
    }
}

def github_request(method, url, data=None):
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "HireRadar-Deploy/1.0"
    }
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as res:
            return json.loads(res.read()), res.status
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        # 404 is ok — means file doesn't exist yet (new file)
        if e.code == 404:
            return None, 404
        raise Exception(f"GitHub API error {e.code}: {body}")

def get_file_sha(owner, repo, path, branch="main"):
    url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}?ref={branch}"
    data, status = github_request("GET", url)
    if status == 404 or data is None:
        return None
    return data.get("sha")

def commit_file(owner, repo, path, content, message, branch="main", sha=None):
    url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
    content_b64 = base64.b64encode(content.encode()).decode()
    payload = {
        "message": message,
        "content": content_b64,
        "branch":  branch,
    }
    if sha:
        payload["sha"] = sha
    data, status = github_request("PUT", url, payload)
    return data

@app.route(route="deploy", methods=["POST", "OPTIONS"])
def deploy(req: func.HttpRequest) -> func.HttpResponse:
    # CORS headers
    headers = {
        "Access-Control-Allow-Origin":  "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, x-deploy-secret",
        "Content-Type": "application/json",
    }

    if req.method == "OPTIONS":
        return func.HttpResponse("", status_code=200, headers=headers)

    # Optional secret check
    deploy_secret = os.environ.get("DEPLOY_SECRET", "")
    if deploy_secret:
        provided = req.headers.get("x-deploy-secret", "")
        if provided != deploy_secret:
            return func.HttpResponse(
                json.dumps({"error": "Unauthorized"}),
                status_code=401, headers=headers
            )

    if not GITHUB_TOKEN:
        return func.HttpResponse(
            json.dumps({"error": "GITHUB_TOKEN not configured"}),
            status_code=500, headers=headers
        )

    try:
        body = req.get_json()
    except Exception:
        return func.HttpResponse(
            json.dumps({"error": "Invalid JSON body"}),
            status_code=400, headers=headers
        )

    files   = body.get("files", [])
    results = []

    for f in files:
        repo_key = f.get("repo")
        path     = f.get("path")
        content  = f.get("content", "")
        branch   = f.get("branch", "main")

        if repo_key not in ALLOWED_REPOS:
            results.append({"path": path, "status": "error", "error": f"Repo '{repo_key}' not allowed"})
            continue

        cfg = ALLOWED_REPOS[repo_key]
        if path not in cfg["allowed_paths"]:
            results.append({"path": path, "status": "error", "error": f"Path '{path}' not allowed"})
            continue

        try:
            sha = get_file_sha(cfg["owner"], cfg["repo"], path, branch)
            commit_msg = f"🤖 HireRadar auto-deploy: Update {path}"
            result = commit_file(cfg["owner"], cfg["repo"], path, content, commit_msg, branch, sha)
            commit_sha = result.get("commit", {}).get("sha", "")[:7] if result else "unknown"
            results.append({
                "path":   path,
                "repo":   repo_key,
                "status": "success",
                "commit": commit_sha,
                "url":    f"https://github.com/{cfg['owner']}/{cfg['repo']}/commit/{commit_sha}"
            })
            logging.info(f"✅ Deployed {path} to {repo_key} @ {commit_sha}")
        except Exception as e:
            results.append({"path": path, "repo": repo_key, "status": "error", "error": str(e)})
            logging.error(f"❌ Deploy error for {path}: {e}")

    all_ok = all(r["status"] == "success" for r in results)
    return func.HttpResponse(
        json.dumps({"success": all_ok, "results": results}),
        status_code=200 if all_ok else 207,
        headers=headers
    )
