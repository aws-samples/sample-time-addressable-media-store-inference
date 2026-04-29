"""
Register the tams-inference webhook with the TAMS API.

Reads the webhook URL and API key from the CloudFormation stack outputs
and Secrets Manager, then registers with TAMS.

Usage:
  python3 scripts/register_tams_webhook.py
  python3 scripts/register_tams_webhook.py --uid prod
  python3 scripts/register_tams_webhook.py --list          # list existing webhooks
  python3 scripts/register_tams_webhook.py --delete <id>   # delete a webhook
"""

import argparse
import json
import os
import urllib.request
import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")


def get_cognito_token(username, password, client_id, client_secret=None, pool_id=None):
    """Get Cognito AccessToken. Tries USER_PASSWORD_AUTH, then SRP if pool_id provided."""
    import hashlib, hmac, base64

    cogn = boto3.client("cognito-idp", region_name=REGION)

    def _secret_hash(uname):
        if not client_secret:
            return None
        msg = uname + client_id
        return base64.b64encode(
            hmac.new(client_secret.encode(), msg.encode(), hashlib.sha256).digest()
        ).decode()

    auth_params = {"USERNAME": username, "PASSWORD": password}
    sh = _secret_hash(username)
    if sh:
        auth_params["SECRET_HASH"] = sh

    # Try USER_PASSWORD_AUTH first
    try:
        resp = cogn.initiate_auth(
            AuthFlow="USER_PASSWORD_AUTH",
            ClientId=client_id,
            AuthParameters=auth_params,
        )
        return resp["AuthenticationResult"]["AccessToken"]
    except Exception:
        pass

    # Fall back to SRP (requires pool_id)
    if pool_id:
        from warrant_lite import WarrantLite
        wl = WarrantLite(
            username=username,
            password=password,
            pool_id=pool_id,
            client_id=client_id,
            client_secret=client_secret,
            client=cogn,
        )
        tokens = wl.authenticate_user()
        return tokens["AuthenticationResult"]["AccessToken"]

    raise RuntimeError(
        "USER_PASSWORD_AUTH not enabled for this client. "
        "Provide --pool-id for SRP authentication."
    )


def get_stack_outputs(uid):
    """Get webhook URL and API key from CloudFormation stack."""
    cf = boto3.client("cloudformation", region_name=REGION)
    sm = boto3.client("secretsmanager", region_name=REGION)

    stack_name = f"tams-inference-{uid}"
    stacks = cf.describe_stacks(StackName=stack_name)["Stacks"]
    if not stacks:
        raise RuntimeError(f"Stack {stack_name} not found")

    outputs = {o["OutputKey"]: o["OutputValue"] for o in stacks[0]["Outputs"]}
    webhook_url = outputs.get("WebhookUrl")
    secret_arn = outputs.get("WebhookApiKeySecretArn")

    if not webhook_url or not secret_arn:
        raise RuntimeError(f"Missing outputs in stack {stack_name}")

    secret = sm.get_secret_value(SecretId=secret_arn)
    api_key = json.loads(secret["SecretString"])["apiKey"]

    return webhook_url, api_key


def tams_request(method, path, token, tams_api, body=None):
    """Make a request to the TAMS API."""
    url = f"{tams_api}{path}"
    if not url.startswith("https://"):
        raise ValueError(f"Only HTTPS URLs are allowed, got: {url}")
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req) as resp:  # nosec B310 # nosemgrep: dynamic-urllib-use-detected
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        print(f"HTTP Error {e.code}: {body.decode('utf-8', errors='replace')}")
        try:
            return e.code, json.loads(body) if body else {"error": str(e)}
        except Exception:
            return e.code, {"error": f"HTTP {e.code}: {body.decode('utf-8', errors='replace')}"}


def list_webhooks(token, tams_api):
    """List all registered TAMS webhooks."""
    status, data = tams_request("GET", "/service/webhooks", token, tams_api)
    if status != 200:
        print(f"Error {status}: {data}")
        return
    print(f"Total: {len(data)} webhooks\n")
    for w in data:
        print(f"  id     : {w['id']}")
        print(f"  url    : {w['url']}")
        print(f"  key    : {w.get('api_key_name', '')}")
        print(f"  events : {w.get('events', [])}")
        print(f"  status : {w['status']}")
        print("  ---")


def register_webhook(token, tams_api, webhook_url, api_key, flow_ids=None):
    """Register a new webhook with TAMS."""
    body = {
        "url": webhook_url,
        "api_key_name": "x-api-key",
        "api_key_value": api_key,
        "events": ["flows/segments_added", "flows/created", "flows/updated"],
    }
    if flow_ids:
        body["flow_ids"] = flow_ids
        print(f"  Flow IDs  : {flow_ids}")

    print(f"  Body      : {json.dumps(body, indent=2)}")
    status, data = tams_request("POST", "/service/webhooks", token, tams_api, body)
    if status in (200, 201):
        print(f"Webhook registered successfully!")
        print(f"  id     : {data.get('id')}")
        print(f"  url    : {data.get('url')}")
        print(f"  status : {data.get('status')}")
    else:
        print(f"Error {status}: {json.dumps(data, indent=2)}")


def delete_webhook(token, tams_api, webhook_id):
    """Delete a webhook from TAMS."""
    status, data = tams_request("DELETE", f"/service/webhooks/{webhook_id}", token, tams_api)
    if status in (200, 204):
        print(f"Webhook {webhook_id} deleted.")
    else:
        print(f"Error {status}: {json.dumps(data, indent=2)}")


def main():
    parser = argparse.ArgumentParser(description="Register tams-inference webhook with TAMS")
    parser.add_argument("--uid", default="dev", help="UniqueId suffix (default: dev)")
    parser.add_argument("--tams-api", required=True, help="TAMS API endpoint URL")
    parser.add_argument("--cognito-client-id", required=True, help="Cognito Client ID")
    parser.add_argument("--cognito-client-secret", default=None, help="Cognito Client Secret (if configured)")
    parser.add_argument("--pool-id", default=None, help="Cognito User Pool ID (required for SRP auth)")
    parser.add_argument("--username", required=True, help="Cognito username")
    parser.add_argument("--password", required=True, help="Cognito password")
    parser.add_argument("--list", action="store_true", help="List all webhooks")
    parser.add_argument("--delete", metavar="ID", help="Delete a webhook by ID")
    parser.add_argument("--flow-ids", help="Comma-separated list of flow IDs to subscribe to")
    args = parser.parse_args()

    print("Authenticating with TAMS...")
    token = get_cognito_token(args.username, args.password, args.cognito_client_id, args.cognito_client_secret, args.pool_id)

    if args.list:
        list_webhooks(token, args.tams_api)
        return

    if args.delete:
        delete_webhook(token, args.tams_api, args.delete)
        return

    print(f"Reading stack outputs for tams-inference-{args.uid}...")
    webhook_url, api_key = get_stack_outputs(args.uid)
    print(f"  Webhook URL : {webhook_url}")
    print(f"  API Key     : {api_key[:8]}...")
    print()

    flow_ids = [f.strip() for f in args.flow_ids.split(",") if f.strip()] if args.flow_ids else None
    register_webhook(token, args.tams_api, webhook_url, api_key, flow_ids)


if __name__ == "__main__":
    main()
