"""Client for a mailbox endpoint. The address comes from SKICKA_URL;
the caller's card is held per request and never logged or stored."""

import contextlib
import contextvars
import os
import time

from python_kit.http import Client, HttpError

_card = contextvars.ContextVar("skicka_card", default=None)
# Some zones block non-browser User-Agents; a browser one passes.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


@contextlib.contextmanager
def present_card(token):
    """Present this request's card. Set it inside the route: plain
    route functions run in threads, so a card set in a dependency,
    which runs in another context, is lost."""
    reset = _card.set(token or None)
    try:
        yield
    finally:
        _card.reset(reset)


class SkickaError(Exception):
    pass


class SkickaClient:
    def __init__(self, base_url=None):
        base = (base_url or os.environ.get("SKICKA_URL") or "").rstrip("/")
        if not base:
            raise RuntimeError("set SKICKA_URL to the endpoint address")
        self._http = Client(base, headers={"user-agent": UA},
                            read=30.0, total=35.0)

    def _request(self, method, path, body=None):
        headers = {}
        if _card.get():
            headers["x-skicka-oidc-token"] = _card.get()
            self._http.secrets = (_card.get(),)
        try:
            return self._http.json(method, path, json=body, headers=headers)
        except HttpError as error:
            raise SkickaError(f"skicka {method} {path}: {error}") from None

    def providers(self):
        """Deprecated: providers are skicka's business, not the
        caller's. Kept one release for callers not yet migrated."""
        return self._request("GET", "/providers")["providers"]

    def domains(self, provider=None):
        """The merged catalogue of domains a mailbox can be created
        on right now. A provider argument is the deprecated form."""
        path = "/domains" if provider is None else f"/domains?provider={provider}"
        return self._request("GET", path)["domains"]

    def resolve_provider(self, domain):
        """Deprecated: pin a domain instead of resolving a provider."""
        try:
            return self._request("GET", f"/resolve?domain={domain}")["provider"]
        except SkickaError as error:
            raise ValueError(f"no provider offers domain {domain!r}") from error

    def wait(self, mailbox_id, kind, timeout, seen=None):
        return self._request("POST", f"/mailboxes/{mailbox_id}/wait",
                             {"kind": kind, "timeout": timeout,
                              "seen": list(seen or ())})

    def create_mailbox(self, domain=None, *, provider=None):
        """Create on the pinned domain, or any domain skicka picks.
        A provider is the deprecated form, kept one release."""
        body = {}
        if domain:
            body["domain"] = domain
        if provider:
            body["provider"] = provider
        return self._request("POST", "/mailboxes", body)

    def mailbox_messages(self, mailbox_id):
        return self._request("GET", f"/mailboxes/{mailbox_id}/messages")["messages"]

    def delete_mailbox(self, mailbox_id):
        return self._request("DELETE", f"/mailboxes/{mailbox_id}")


class SkickaMailbox:
    def __init__(self, client, mailbox_id, address=None, provider=None):
        self.client, self.id = client, mailbox_id
        self.address, self.provider = address, provider

    def messages(self):
        return self.client.mailbox_messages(self.id)

    def _wait(self, kind, timeout, seen):
        deadline = time.monotonic() + timeout
        while True:
            chunk = max(0, min(25, deadline - time.monotonic()))
            value = self.client.wait(self.id, kind, chunk, seen).get(kind)
            if value or time.monotonic() >= deadline:
                return value

    def wait_for_code(self, timeout=120, seen=None):
        return self._wait("code", timeout, seen)

    def wait_for_link(self, timeout=180, seen=None):
        return self._wait("link", timeout, seen)

    def delete(self):
        return self.client.delete_mailbox(self.id)


def new_mailbox(domain=None, *, provider=None):
    """(live mailbox, its details). Pin a domain, or let skicka
    pick. A provider is the deprecated form, kept one release."""
    client = SkickaClient()
    created = client.create_mailbox(domain, provider=provider)
    creds = created.get("credentials") or {}
    box = {"id": created["id"], "address": created["address"],
           "provider": created["provider"], "domain": created.get("domain"),
           "expires_at": created.get("expires_at"),
           "password": creds.get("password"), "token": creds.get("token")}
    return SkickaMailbox(client, box["id"], box["address"],
                         box["provider"]), box


def attach(record):
    """Reopen the mailbox of an account record by its endpoint id."""
    mailbox = record.get("mailbox") or {}
    mailbox_id = mailbox.get("id")
    if not mailbox_id or str(mailbox_id).startswith("legacy:"):
        raise RuntimeError("mailbox has no endpoint id in the record")
    return SkickaMailbox(SkickaClient(), mailbox_id,
                         mailbox.get("address"), mailbox.get("provider"))
