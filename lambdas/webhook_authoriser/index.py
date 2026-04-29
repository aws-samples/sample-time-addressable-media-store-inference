import os
import json
import boto3

sm = boto3.client("secretsmanager")
SECRET_ARN = os.environ["SECRET_ARN"]


def get_expected_key():
    resp = sm.get_secret_value(SecretId=SECRET_ARN)
    return json.loads(resp["SecretString"])["apiKey"]


def handler(event, context):
    """
    HTTP API v2 simple response authoriser.
    Returns {"isAuthorized": true/false}
    Note: HTTP API v2 lowercases all header names.
    """
    headers = event.get("headers", {})
    # HTTP API v2 lowercases headers — check both cases
    token = headers.get("x-api-key") or headers.get("X-Api-Key", "")
    try:
        expected = get_expected_key()
        if token and token == expected:
            return {"isAuthorized": True}
    except Exception as e:
        print(f"Authoriser error: {e}")
    print(f"Auth failed. Headers received: {list(headers.keys())}")
    return {"isAuthorized": False}
