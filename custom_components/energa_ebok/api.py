"""Client for the Energa Obrót customer portal ENERGA24 (https://24.energa.pl).

The portal is a Next.js app on top of a REST API (/api/...). Sign-in goes
through Keycloak (realm Energa-Selfcare, public client energa-selfcare,
authorization code with PKCE). The API wants the access token as a Bearer
token plus the Keycloak user id in a "KeycloakId" header. Access tokens live
5 minutes, refresh tokens 30 days ("remember me").
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import hashlib
import html
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://24.energa.pl"
PORTAL_URL = f"{BASE_URL}/ss"
OIDC_URL = f"{BASE_URL}/auth/realms/Energa-Selfcare/protocol/openid-connect"
CLIENT_ID = "energa-selfcare"
REDIRECT_URI = f"{BASE_URL}/ss/"
TIMEOUT = aiohttp.ClientTimeout(total=30)

LOGIN_FORM = re.compile(r'<form[^>]*\bid="kc-form-login"[^>]*\baction="([^"]+)"', re.S)
FEEDBACK = re.compile(
    r'class="[^"]*(?:kc-feedback-text|alert-error|input-error)[^"]*"[^>]*>(.*?)</', re.S
)
TAGS = re.compile(r"<[^>]+>")


class EnergaError(Exception):
    """The portal could not be reached or answered unexpectedly."""


class EnergaAuthError(EnergaError):
    """Wrong e-mail or password, or the account needs an action in the browser."""


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


@dataclass(slots=True)
class EnergaAddress:
    """Address of a metering point."""

    street: str | None
    house: str | None
    apartment: str | None
    zip_code: str | None
    city: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any] | None) -> EnergaAddress:
        raw = raw or {}
        return cls(
            raw.get("streetName"),
            raw.get("houseNumber"),
            raw.get("apartmentNumber"),
            raw.get("zipCode"),
            raw.get("cityName"),
        )

    def __str__(self) -> str:
        number = "/".join(p for p in (self.house, self.apartment) if p)
        street = " ".join(p for p in (self.street, number) if p)
        town = " ".join(p for p in (self.zip_code, self.city) if p)
        return ", ".join(p for p in (street, town) if p)


@dataclass(slots=True)
class EnergaInvoicePpe:
    """One metering point's part of an invoice."""

    ppe: str
    start: date | None
    end: date | None
    amount: float | None  # gross
    net_amount: float | None
    consumption: float | None
    unit: str
    zones: dict[str, float]  # meter time frame (CALDOB, DZIEN, NOC...) -> quantity

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> EnergaInvoicePpe:
        zones: dict[str, float] = {}
        for zone in raw.get("consumptions") or []:
            if (quantity := _float(zone.get("quantity"))) is not None:
                zones[str(zone.get("meterTimeFrame"))] = quantity
        # The API names are misleading: "invoicePositionPrice" is the net
        # amount and "invoicePositionTaxRate" the gross one (= "amount").
        return cls(
            ppe=str(raw.get("ppeNumber") or ""),
            start=_date(raw.get("startDate")),
            end=_date(raw.get("endDate")),
            amount=_float(raw.get("amount")),
            net_amount=_float(raw.get("invoicePositionPrice")),
            consumption=_float(raw.get("consumption")),
            unit=raw.get("measurmentUnit") or "kWh",
            zones=zones,
        )


@dataclass(slots=True)
class EnergaInvoice:
    """An invoice or another accounting document (e.g. an interest note)."""

    ident: str
    number: str
    title: str
    document_type: str
    issue_date: date | None
    due_date: date | None
    amount: float
    to_pay: float
    interest: float
    status: str  # PAYABLE, PENDING (being booked), PAID
    payment_dates: list[date]
    ppes: list[EnergaInvoicePpe]

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> EnergaInvoice:
        return cls(
            ident=str(raw.get("documentId") or raw.get("invoiceNumber")),
            number=raw.get("invoiceNumber") or "",
            title=raw.get("documentTitle") or "",
            document_type=raw.get("documentType") or "",
            issue_date=_date(raw.get("issueDate")),
            due_date=_date(raw.get("paymentDate")),
            amount=_float(raw.get("invoiceAmount")) or 0.0,
            to_pay=_float(raw.get("payment")) or 0.0,
            interest=_float(raw.get("accruedInterest")) or 0.0,
            status=raw.get("status") or "",
            payment_dates=[d for v in raw.get("dateOfPayments") or [] if (d := _date(v))],
            ppes=[EnergaInvoicePpe.from_api(p) for p in raw.get("ppes") or []],
        )

    @property
    def payable(self) -> bool:
        """Something is left to pay and no payment is being booked."""
        return self.status == "PAYABLE" and self.to_pay > 0

    @property
    def awaiting_booking(self) -> bool:
        """Paid, but the payment is not booked yet ("Księgowanie" in the portal)."""
        return self.status == "PENDING"


@dataclass(slots=True)
class EnergaPayment:
    """A booked payment."""

    ident: str
    date: date | None
    amount: float
    kind: str

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> EnergaPayment:
        return cls(
            ident=str(raw.get("paymentId") or raw.get("date")),
            date=_date(raw.get("date")),
            amount=_float(raw.get("amount")) or 0.0,
            kind=raw.get("paymentType") or "",
        )


@dataclass(slots=True)
class EnergaPpe:
    """A metering point (PPE) with its agreement details."""

    number: str
    address: EnergaAddress
    meter_number: str | None = None
    tariff: str | None = None
    product: str | None = None
    agreement_number: str | None = None
    agreement_type: str | None = None
    agreement_sign_date: date | None = None
    meter_type: str | None = None
    meter_phase: str | None = None
    contracted_capacity: str | None = None
    settlement_period: str | None = None
    invoice_type: str | None = None


@dataclass(slots=True)
class EnergaAccount:
    """A billing account ("profil rozliczeniowy") of a customer."""

    client_number: str
    account_number: str
    client_name: str
    client_type: str
    account_type: str
    balance: float | None
    payment_processing: bool
    ppes: list[EnergaPpe]


@dataclass(slots=True)
class EnergaAccountData:
    """Everything fetched for one account in one update."""

    account: EnergaAccount
    invoices: list[EnergaInvoice] = field(default_factory=list)  # newest first
    payments: list[EnergaPayment] = field(default_factory=list)  # newest first
    pending_payments: list[dict[str, Any]] = field(default_factory=list)
    bank_account: str | None = None
    unread_messages: int | None = None
    messages: int | None = None


def _jwt_claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


class EnergaClient:
    """Signs in with e-mail and password and reads the customer's data."""

    def __init__(self, session: aiohttp.ClientSession, username: str, password: str) -> None:
        """Initialize the client; the session needs its own cookie jar."""
        self._session = session
        self._username = username
        self._password = password
        self._access_token: str | None = None
        self._access_expires = 0.0
        self._refresh_token: str | None = None
        self._refresh_expires = 0.0
        self._lock = asyncio.Lock()
        self.user_id: str | None = None
        self.email: str | None = None

    # ---------------------------------------------------------------- auth

    async def login(self) -> None:
        """Sign in through the Keycloak login form (authorization code + PKCE)."""
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_hex(16)
        params = {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "state": state,
            "response_mode": "fragment",
            "response_type": "code",
            "scope": "openid",
            "nonce": secrets.token_hex(16),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        # A fresh login must not reuse a half-finished Keycloak session.
        self._session.cookie_jar.clear()
        try:
            async with self._session.get(
                f"{OIDC_URL}/auth", params=params, timeout=TIMEOUT
            ) as resp:
                page = await resp.text()
                if resp.status != 200:
                    raise EnergaError(f"Login page: HTTP {resp.status}")
            if not (match := LOGIN_FORM.search(page)):
                raise EnergaError("Login form not found")
            async with self._session.post(
                html.unescape(match.group(1)),
                data={
                    "username": self._username,
                    "password": self._password,
                    "rememberMe": "on",
                    "credentialId": "",
                },
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as resp:
                location = resp.headers.get("Location", "")
                page = await resp.text() if resp.status == 200 else ""
        except aiohttp.ClientError as err:
            raise EnergaError(f"Login failed: {err}") from err

        fragment = parse_qs(urlparse(location).fragment)
        if not location.startswith(REDIRECT_URI) or "code" not in fragment:
            if feedback := FEEDBACK.search(page):
                message = html.unescape(TAGS.sub("", feedback.group(1))).strip()
            elif LOGIN_FORM.search(page):
                message = "login form shown again"
            else:
                # e.g. a required action (new password, terms) - only the browser can do it
                message = "the portal asks for an action - sign in at 24.energa.pl"
            raise EnergaAuthError(message or "login rejected")
        if fragment.get("state", [""])[0] != state:
            raise EnergaError("Login state mismatch")

        await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": fragment["code"][0],
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            }
        )

    async def _token_request(self, data: dict[str, str]) -> None:
        try:
            async with self._session.post(
                f"{OIDC_URL}/token", data=data, timeout=TIMEOUT
            ) as resp:
                body = await resp.json(content_type=None)
                status = resp.status
        except (aiohttp.ClientError, ValueError) as err:
            raise EnergaError(f"Token request failed: {err}") from err
        if status in (400, 401):
            raise EnergaAuthError(str(body.get("error_description") or body.get("error")))
        if status != 200 or "access_token" not in body:
            raise EnergaError(f"Token request: HTTP {status}")
        now = time.monotonic()
        self._access_token = body["access_token"]
        self._access_expires = now + int(body.get("expires_in", 300)) - 30
        self._refresh_token = body.get("refresh_token")
        self._refresh_expires = now + int(body.get("refresh_expires_in", 0)) - 60
        claims = _jwt_claims(self._access_token)
        self.user_id = claims.get("sub")
        self.email = claims.get("email") or claims.get("preferred_username")

    async def _ensure_token(self) -> str:
        async with self._lock:
            now = time.monotonic()
            if self._access_token and now < self._access_expires:
                return self._access_token
            if self._refresh_token and now < self._refresh_expires:
                try:
                    await self._token_request(
                        {
                            "grant_type": "refresh_token",
                            "refresh_token": self._refresh_token,
                            "client_id": CLIENT_ID,
                        }
                    )
                    assert self._access_token
                    return self._access_token
                except EnergaAuthError:
                    _LOGGER.debug("Refresh token rejected, signing in again")
            await self.login()
            assert self._access_token
            return self._access_token

    # ----------------------------------------------------------------- API

    async def _request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None, body: Any = None
    ) -> Any:
        for attempt in (1, 2):
            token = await self._ensure_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "KeycloakId": self.user_id or "",
                "X-Client-Type": "WEB",
                "Accept": "application/json",
            }
            try:
                async with self._session.request(
                    method,
                    f"{BASE_URL}{path}",
                    params=params,
                    json=body,
                    headers=headers,
                    allow_redirects=False,
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status == 401 and attempt == 1:
                        # token revoked (e.g. logout elsewhere) - sign in again
                        self._access_token = self._refresh_token = None
                        continue
                    if resp.status == 401:
                        raise EnergaAuthError(f"{path}: HTTP 401")
                    if resp.status == 204:
                        return None
                    if resp.status != 200:
                        raise EnergaError(f"{path}: HTTP {resp.status}")
                    return await resp.json(content_type=None)
            except aiohttp.ClientError as err:
                raise EnergaError(f"{path}: {err}") from err
            except ValueError as err:
                raise EnergaError(f"{path}: invalid JSON") from err
        raise EnergaAuthError(path)

    async def get_accounts(self) -> list[EnergaAccount]:
        """Billing accounts of all customers the login has access to."""
        await self._ensure_token()
        data = await self._request(
            "POST", "/api/dashboard", body={"keycloakId": self.user_id, "email": self.email}
        )
        accounts = []
        for client in (data.get("clients") or []) + (data.get("b2bClients") or []):
            if client.get("failed"):
                _LOGGER.warning("eBOK could not load customer %s", client.get("clientNumber"))
                continue
            for profile in client.get("invoiceProfile") or []:
                if profile.get("archived"):
                    continue
                accounts.append(
                    EnergaAccount(
                        client_number=str(profile.get("clientNumber") or client["clientNumber"]),
                        account_number=str(profile["accountNumber"]),
                        client_name=client.get("clientName") or "",
                        client_type=client.get("clientType") or "",
                        account_type=profile.get("accountType") or "",
                        balance=_float(profile.get("balance")),
                        payment_processing=bool(profile.get("paymentProcessing")),
                        ppes=[
                            EnergaPpe(
                                number=str(p["ppeNumber"]),
                                address=EnergaAddress.from_api(p.get("meterAddress")),
                            )
                            for p in profile.get("ppes") or []
                        ],
                    )
                )
        return accounts

    def _account_path(self, account: EnergaAccount) -> str:
        return f"/api/clients/{account.client_number}/accounts/{account.account_number}"

    async def get_invoices(self, account: EnergaAccount, since: date, until: date) -> list[EnergaInvoice]:
        """Invoices issued in the range, newest first."""
        invoices: list[EnergaInvoice] = []
        for page in range(10):
            raw = await self._request(
                "GET",
                f"{self._account_path(account)}/invoices",
                params={
                    "page": page,
                    "size": 100,
                    "localDateFrom": since.isoformat(),
                    "localDateTo": until.isoformat(),
                },
            )
            invoices.extend(EnergaInvoice.from_api(i) for i in raw or [])
            if not raw or len(raw) < 100:
                break
        invoices.sort(key=lambda i: (i.issue_date or date.min, i.number), reverse=True)
        return invoices

    async def get_payments(self, account: EnergaAccount, since: date, until: date) -> list[EnergaPayment]:
        """Booked payments in the range, newest first."""
        raw = await self._request(
            "GET",
            f"/api/accounts/{account.account_number}/payments",
            params={
                "accountId": account.account_number,
                "page": 0,
                "size": 100,
                "localDateFrom": since.isoformat(),
                "localDateTo": until.isoformat(),
            },
        )
        payments = [EnergaPayment.from_api(p) for p in raw or []]
        payments.sort(key=lambda p: p.date or date.min, reverse=True)
        return payments

    async def get_pending_payments(self, account: EnergaAccount) -> list[dict[str, Any]]:
        """Online payments started in the portal and not booked yet."""
        return await self._request(
            "GET", f"/api/accounts/{account.account_number}/payments/pending"
        ) or []

    async def get_bank_account(self, account: EnergaAccount) -> str | None:
        """Individual bank account number for transfers."""
        raw = await self._request("GET", f"{self._account_path(account)}/bankNumber")
        return (raw or {}).get("accountNumber")

    async def get_unread_counts(self, account: EnergaAccount) -> dict[str, Any]:
        """Unread portal messages and tickets."""
        return await self._request("GET", f"{self._account_path(account)}/unread-counts") or {}

    async def update_agreements(self, account: EnergaAccount) -> None:
        """Add agreement and meter details to the account's metering points."""
        raw = await self._request("GET", f"{self._account_path(account)}/agreements") or {}
        by_number = {p.number: p for p in account.ppes}
        for agreement in raw.get("agreements") or []:
            for item in agreement.get("ppes") or []:
                if (ppe := by_number.get(str(item.get("ppeNumber")))) is None:
                    continue
                ppe.meter_number = item.get("meterNumber") or None
                ppe.tariff = item.get("tariffGroup") or None
                ppe.product = item.get("productName") or None
                ppe.agreement_number = agreement.get("agreementNumber")
                ppe.agreement_type = agreement.get("agreementType")
                sign = agreement.get("agreementSignDate") or ""
                try:
                    ppe.agreement_sign_date = datetime.strptime(sign, "%d.%m.%Y").date()
                except ValueError:
                    ppe.agreement_sign_date = None
                ppe.meter_type = item.get("meterType")
                ppe.meter_phase = item.get("meterPhase")
                ppe.contracted_capacity = item.get("contractedCapacity")
                ppe.settlement_period = item.get("settlementPeriod")
                ppe.invoice_type = item.get("invoiceType")


def history_range(today: date, days: int) -> tuple[date, date]:
    """Date range for invoice and payment lists."""
    return today - timedelta(days=days), today
