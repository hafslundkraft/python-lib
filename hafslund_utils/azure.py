import json
import logging
import os
import shlex
import subprocess
import sys
from collections import defaultdict
from typing import Dict, Optional

import requests
from azure.cli.core import get_default_cli

# this module uses reST style docstrings
MAX_INT = sys.maxsize
MGMT_API_RESOURCE_URL = "https://management.azure.com"
MGMT_API_BASE_URL = MGMT_API_RESOURCE_URL
GRAPH_API_RESOURCE_URL = "https://graph.microsoft.com"
GRAPH_API_BASE_URL = f"{GRAPH_API_RESOURCE_URL}/v1.0"


def az(args_str):
    """
    Execute an Azure CLI command and return the result or error.
    E.g. az("account management-group entities list")
    :param args_str:
    :return:
    """
    args = shlex.split(args_str)
    cli = get_default_cli()
    with open(os.devnull, "w", encoding="utf-8") as f:
        try:
            cli.invoke(args, out_file=f)
        except SystemExit as e:
            raise ValueError(f"error executing Azure CLI command: {args_str}. Exit code {e.code}") from e

    if cli.result.result is not None:
        return cli.result.result
    if cli.result.error:
        raise ValueError(f"azure CLI command failed: {args_str}. Error: {cli.result.error}")
    return None


def get_parent_scopes(original_scope):
    """
    Get a list of parent scopes of a given subscription or management group scope. Scope can be e.g.
    /subscriptions/12345678-1234-1234-1234-123456789012/ or
    /providers/Microsoft.Management/managementGroups/my-mgmt-group
    :param original_scope:
    :return: List of parent scopes in order. The first element is the tenant root. The last element is the
    immediate parent of the original scope.
    """
    all_entities = az("account management-group entities list")
    name_to_entity_map = defaultdict(list)
    id_to_entity_map = {}
    parent_scopes = []
    for entity in all_entities:
        id_to_entity_map[entity['id']] = entity
        name_to_entity_map[entity['name']].append(entity)

    if original_scope in id_to_entity_map:
        original_scope_entity = id_to_entity_map[original_scope]
        parent_name_chain = original_scope_entity.get('parentNameChain', [])
        for parent_name in parent_name_chain:
            assert len(name_to_entity_map[parent_name]) == 1, f"Expected exactly one entity with name {parent_name}, got {len(name_to_entity_map[parent_name])} ({name_to_entity_map[parent_name]})"
            parent_entity = name_to_entity_map[parent_name][0]
            parent_scopes.append(parent_entity['id'])
        return parent_scopes
    else:
        raise Exception(f"Could not find parent scopes for {original_scope}")


def get_all_mgmt_groups():
    """
    Get a list of all management groups in the tenant.
    :return: List of management group entities.
    """
    all_entities = az("account management-group entities list")
    return [entity for entity in all_entities if entity['type'] == 'Microsoft.Management/managementGroups']


def get_all_subscriptions():
    """
    Get a list of all subscriptions in the tenant.
    :return: List of subscription entities.
    """
    all_entities = az("account management-group entities list")
    return [entity for entity in all_entities if entity['type'] == '/subscriptions']


class AzureClient:
    """
    A class to manage Azure API sessions and requests.
    This class is used to manage sessions for the Azure Management API and the Microsoft Graph API.
    It handles authentication using either static tokens or GitHub OIDC.
    The class is initialized with a logger, a dictionary mapping resource URLs to environment variable names,
    and optional parameters for GitHub OIDC authentication.
    :param logger: A logger instance for logging messages.
    :param resource_url_to_token_env_var: A dictionary mapping resource URLs to environment variable names.
    :param use_github_oidc: A boolean indicating whether to use GitHub OIDC for authentication.
    :param client_id: The client ID for GitHub OIDC authentication.
    :param tenant_id: The tenant ID for GitHub OIDC authentication.
    """
    def __init__(
        self,
        logger,
        resource_url_to_token_env_var: Dict[str, Dict[str, str]],
        use_github_oidc: bool = False,
        client_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ):
        self.mgmt_api_base_url = MGMT_API_BASE_URL
        self.graph_api_base_url = GRAPH_API_BASE_URL
        self.logger = logger
        self.resource_url_to_token_env_var = resource_url_to_token_env_var
        self.client_id = client_id
        self.tenant_id = tenant_id
        self.use_github_oidc = use_github_oidc
        if use_github_oidc:
            log_in_with_github_oidc(logger, client_id, tenant_id)

        self.sessions = {}
        for url in resource_url_to_token_env_var.keys():
            self.sessions[url] = self.instantiate_azure_session(url, use_github_oidc)

    def instantiate_azure_session(self, resource_url, use_github_oidc, session=None):
        """
        Instantiate an Azure session for a given resource URL.
        :param resource_url: The resource URL for which to create the session. E.g. "https://management.azure.com" or "https://graph.microsoft.com"
        :param use_github_oidc: A boolean indicating whether to use GitHub OIDC for authentication.
        :param session: An optional requests session to use for the request.
        :return:
        """
        if use_github_oidc:
            token = get_azure_token(self.logger, resource_url)
        else:
            try:
                env_var_name = self.resource_url_to_token_env_var[resource_url]["env_var"]
            except KeyError:
                raise ValueError(f"no environment variable found for resource url {resource_url}")
            token = os.getenv(env_var_name)
            if token is None:
                raise ValueError(f"The {env_var_name} environment variable is not set")
        if session is None:
            session = requests.Session()
        session.headers.update({'Authorization': f'Bearer {token}'})
        session.token = token
        return session

    def request(self, method, url, retry_on_auth_failure=True, **kwargs):
        """
        Make a request to the Azure API using the appropriate session for the resource URL.
        :param method: The HTTP method to use for the request (e.g. GET, POST, etc.).
        :param url: The URL to which the request is sent. This should be a full URL including the resource URL.
        :param retry_on_auth_failure: A boolean indicating whether to retry the request on authentication failure.
        :param kwargs:
        :return:
        """
        resource_url = self.determine_resource_url(url)
        res = self.sessions[resource_url].request(method, url, **kwargs)
        if res.status_code >= 400:
            if retry_on_auth_failure and self.use_github_oidc:
                self.logger.warning(f"got status code {res.status_code} for {url}. making single attempt to re-login, refresh token and retry")
                log_in_with_github_oidc(self.logger, self.client_id, self.tenant_id)
                self.sessions[resource_url] = self.instantiate_azure_session(resource_url, use_github_oidc=True, session=self.sessions[resource_url])
                return self.request(method, url, retry_on_auth_failure=False, **kwargs)
        return res

    def get_graph_objects(self, url, max_objects=MAX_INT, log_level=logging.INFO):
        return self._get_api_objects(url, "@odata.nextLink", max_objects, log_level)


    def get_mgmt_api_objects(self, url, max_objects=MAX_INT, log_level=logging.INFO):
        return self._get_api_objects(url, "nextLink", max_objects, log_level)

    def _get_api_objects(self, url, next_link_key, max_objects=MAX_INT, log_level=logging.INFO):
        accumulated_objects = []
        next_link = str(url)
        while next_link and len(accumulated_objects) < max_objects:
            response = self.request("GET", next_link)
            if response.status_code >= 300:
                err_msg = _get_error_message(response)
                raise ValueError(err_msg)
            response_body = response.json()
            if retrieved_objects := response_body.get('value'):
                accumulated_objects += retrieved_objects
            next_link = response_body.get(next_link_key)
            self.logger.log(log_level, f"retrieved {len(accumulated_objects)} objects")
        return accumulated_objects

    def determine_resource_url(self, url):
        for base_url in self.sessions.keys():
            if url.startswith(base_url):
                return base_url
        raise ValueError(f"no resource URL found for url {url}")


def _get_error_message(response: requests.Response):
    try:
        return f"unexpected status code {response.status_code} when retrieving objects.\n{response.json()['error']['message']}"
    except (KeyError, TypeError):
        return f"unexpected status code {response.status_code} when retrieving objects. {response.text}"


def log_in_with_github_oidc(logger, client_id, tenant_id):
    if not client_id or not tenant_id:
        raise ValueError("client_id and tenant_id are required when use_github_oidc=True")

    federated_token = get_federated_token()
    logger.debug("running: az login --service-principal --username <client_id> --tenant <tenant_id> --federated-token <redacted>")
    result = subprocess.run(
        [
            "az",
            "login",
            "--service-principal",
            "--username",
            client_id,
            "--tenant",
            tenant_id,
            "--federated-token",
            federated_token,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"az login failed with exit code {result.returncode}: {result.stderr.strip()}")


def get_federated_token():
    actions_id_token_request_url = os.getenv("ACTIONS_ID_TOKEN_REQUEST_URL")
    actions_id_token_request_token = os.getenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if actions_id_token_request_url is None:
        raise ValueError("The ACTIONS_ID_TOKEN_REQUEST_URL environment variable is not set")
    if actions_id_token_request_token is None:
        raise ValueError("The ACTIONS_ID_TOKEN_REQUEST_TOKEN environment variable is not set")
    try:
        response = requests.get(
            f"{actions_id_token_request_url}&audience=api://AzureADTokenExchange",
            headers={"Authorization": f"Bearer {actions_id_token_request_token}"},
            timeout=30,
        )
    except requests.RequestException as exc:
        raise ValueError(f"failed to get federated token: {exc}") from exc

    if response.status_code >= 300:
        raise ValueError(f"failed to get federated token. Status code: {response.status_code}, response: {response.text}")
    return response.json()["value"]


def get_azure_token(logger, resource):
    logger.debug("running: az account get-access-token --resource <resource>")
    result = subprocess.run(
        ["az", "account", "get-access-token", "--resource", resource],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"failed to get Azure access token: {result.stderr.strip()}")

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("failed to parse Azure access token response") from exc

    access_token = payload.get("accessToken")
    if not access_token:
        raise ValueError("Azure access token response did not include accessToken")
    return access_token