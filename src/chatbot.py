import asyncio
import json
import re
from contextlib import asynccontextmanager
from collections.abc import Iterator, Mapping
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
import ollama
from fastapi import HTTPException
from httpx2 import ConnectError
from pydantic import BaseModel, ConfigDict, ValidationError

from src.job_agent import (
    get_job_database_path,
    get_preferred_advertisement_url,
)
from src.agent_loop import (
    AgentLoop,
    AgentLoopResult,
    AgentModelError,
    AgentPermissionError,
    AgentToolError,
    AgentToolExecution,
    _serialize_tool_result,
)
from src.config import (
    AGENT_MODEL,
    EMBEDDING_MODEL,
    KEYWORD_WEIGHT,
    MEMORY_MIN_SIMILARITY,
    MEMORY_TOP_K,
    MODEL,
    SEMANTIC_WEIGHT,
    SYSTEM_PROMPT,
    job_agent_configured,
    job_agent_enabled,
    oda_enabled,
)
from src.project_agents import get_project_agent_root
from src.oda_tools import create_live_oda_tool_runtime
from src.embeddings import EmbeddingService
from src.memory import Memory
from src.rag import DocumentRAG
from src.search_query import SearchQueryBuilder
from src.web_search import WebSearchService
from src.web_result_ranker import WebResultRanker
from src.temporal_consistency import (
    TemporalConsistencyPass,
)
from src.tools import (
    create_default_tool_registry,
    create_job_agent_tool_registry,
)
from src.tools.registry import ToolRegistry


_ODA_PRODUCT_GROUP = r"[\w-]+(?:[ \t]+(?!(?:og|hos|på)\b)[\w-]+){0,5}"
_ODA_PRODUCT_LIST = rf"{_ODA_PRODUCT_GROUP}(?:\s*,\s*{_ODA_PRODUCT_GROUP})+\s+og\s+{_ODA_PRODUCT_GROUP}"
_ODA_EXPLICIT_PRODUCT_LIST = re.compile(
    r"\b(?:jeg\s+trenger|finn)\s+"
    rf"({_ODA_PRODUCT_LIST})"
    r"(?=\s*(?:(?:hos|på)\s+oda)?\s*(?:[.!?]|$))",
    re.IGNORECASE,
)
_ODA_BARE_PRODUCT_LIST = re.compile(
    rf"\s*({_ODA_PRODUCT_LIST})\s*[.!?]?\s*",
    re.IGNORECASE,
)
_ODA_RECIPE_REQUEST = re.compile(
    r"\b(?:oppskrift(?:er|en|ene)?|recipes?|lag|lage|tilbered)\b",
    re.IGNORECASE,
)
_ODA_NON_PRODUCT_REQUEST = re.compile(
    r"\b(?:handlekurv\w*|handlekorg\w*|kurv\w*|carts?|ordr\w*|orders?|"
    r"bestil\w*|kvittering\w*|betal\w*|checkout|kjøp\w*|"
    r"legg|legge|tilføye|tøm|tømme|fjern|slett|endre|avbryt|avbestill)\b",
    re.IGNORECASE,
)
_ODA_GLOBAL_SAFETY_INSTRUCTION = re.compile(
    r"\b(?:ikke|aldri|uten\s+å|do\s+not|don't|never|without)\s+"
    r"(?:"
    r"(?:legg(?:e)?|add|put)\s+"
    r"(?:(?:noe|varen|varene|produktet|produkter|det|dem|dette|anything|it|items?)\s+)?"
    r"(?:til\s+)?(?:i|til|to|in|into)\s+"
    r"(?:(?:the|din|min)\s+)?(?:handlekurv\w*|handlekorg\w*|kurv\w*|(?:shopping\s+)?cart)"
    r"|(?:betal(?:e)?|bestill(?:e)?|kjøp(?:e)?|pay|checkout|order|buy)"
    r"(?:\s+(?:noe|noen\s+ting|anything))?(?=\s*(?:$|[.,;!?]|\b(?:og|men|and|but)\b))"
    r")\b",
    re.IGNORECASE,
)
_ODA_FIELD_INSTRUCTION = re.compile(
    r"\b(?:vis|oppgi|list|presenter|returner|show|display)\b|"
    r"\b(?:ikke|aldri|uten\s+å|do\s+not|don't|never|without)\s+"
    r"(?:gjør|gjøre|foreta|utfør|utføre|bruk|bruke|gjennomfør|make|perform|use)\b|"
    r"\b(?:ingen|no)\s+(?:endringer|handlinger|changes|actions)\b",
    re.IGNORECASE,
)
_ODA_SINGLE_PRODUCT = re.compile(
    r"\s*finn\s+([^\W\d_]+(?:-[^\W\d_]+)?)\s+"
    r"(?:hos|på)\s+oda\s*[.!?]?\s*",
    re.IGNORECASE,
)


class _OdaRequestItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str
    constraints: list[str]


class _OdaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    original_text: str
    intent: Literal["product_search", "recipe_search", "other", "uncertain"]
    items: list[_OdaRequestItem]


class _OdaRequestInterpreter:
    async def interpret(self, original_text: str) -> dict:
        try:
            response = await asyncio.to_thread(
                ollama.chat,
                model=AGENT_MODEL,
                format=_OdaRequest.model_json_schema(),
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Interpret the user's Oda request as JSON. Preserve "
                            "original_text exactly. Use product_search for product "
                            "requests, recipe_search for recipe requests, other for "
                            "clearly different Oda requests, and uncertain when "
                            "the intent or items are ambiguous. For searches, list "
                            "each requested product or ingredient as text copied "
                            "from the user, without command words. Copy any "
                            "item-specific constraints from the user, but exclude "
                            "global instructions such as not changing the cart; "
                            "never invent items or constraints. Use empty items "
                            "for other and uncertain. Do not call tools."
                        ),
                    },
                    {"role": "user", "content": original_text},
                ],
            )
        except (httpx.HTTPError, ollama.ResponseError, OSError) as exc:
            raise AgentModelError("Oda request interpretation failed.") from exc
        return _OdaRequest.model_validate_json(response.message.content).model_dump()


def _validate_oda_request(raw_request: object, original_text: str) -> _OdaRequest:
    request = _OdaRequest.model_validate(raw_request)
    if request.original_text != original_text:
        raise ValueError("Oda request text does not match the user input.")
    if request.intent in {"other", "uncertain"}:
        if request.items:
            raise ValueError("Non-search Oda requests must not contain items.")
        return request
    if not request.items:
        raise ValueError("Oda search requests require items.")

    original = original_text.casefold()
    seen = set()
    for item in request.items:
        text = item.text.strip()
        if (
            text != item.text
            or not text
            or not re.search(
                rf"(?<!\w){re.escape(text.casefold())}(?!\w)",
                original,
            )
        ):
            raise ValueError("Oda request contains an invalid item.")

        if _ODA_GLOBAL_SAFETY_INSTRUCTION.search(text):
            text = _ODA_GLOBAL_SAFETY_INSTRUCTION.sub("", text).strip(" \t\r\n.,;:!?")
        if (
            not text
            or re.match(r"^(?:finn|find|jeg trenger)\b", text, re.IGNORECASE)
            or _ODA_NON_PRODUCT_REQUEST.search(text)
            or _ODA_FIELD_INSTRUCTION.search(text)
            or not re.search(rf"(?<!\w){re.escape(text.casefold())}(?!\w)", original)
            or text.casefold() in seen
        ):
            raise ValueError("Oda request contains an invalid item.")
        item.text = text
        seen.add(text.casefold())

        product_constraints = []
        for constraint in item.constraints:
            if (
                not constraint.strip()
                or constraint != constraint.strip()
                or constraint.casefold() not in original
            ):
                raise ValueError("Oda request contains an invalid constraint.")
            if _ODA_GLOBAL_SAFETY_INSTRUCTION.search(constraint):
                remaining = _ODA_GLOBAL_SAFETY_INSTRUCTION.sub("", constraint)
                if remaining.strip(" \t\r\n.,;:!?"):
                    raise ValueError("Oda request contains a mixed constraint.")
                continue
            if (
                _ODA_NON_PRODUCT_REQUEST.search(constraint)
                or _ODA_FIELD_INSTRUCTION.search(constraint)
            ):
                raise ValueError("Oda request contains a non-product constraint.")
            product_constraints.append(constraint)
        item.constraints = product_constraints
    return request


class _OdaSearchRegistry(ToolRegistry):
    def __init__(self, registry: ToolRegistry):
        super().__init__()
        for name in registry.names():
            self.register(registry.get(name))
        self._search_results: dict[str, dict[str, Any]] = {}

    async def execute(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        allow_write: bool = False,
        allow_controlled_execution: bool = False,
    ) -> dict[str, Any]:
        if name != "product_search" or allow_write or allow_controlled_execution:
            return await super().execute(
                name,
                arguments,
                allow_write=allow_write,
                allow_controlled_execution=allow_controlled_execution,
            )
        try:
            key = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False)
        except (TypeError, ValueError):
            return await super().execute(name, arguments)
        if key not in self._search_results:
            self._search_results[key] = await super().execute(name, arguments)
        return deepcopy(self._search_results[key])


_PLANT_BASED_PRODUCT_MARKERS = (
    "plant-based",
    "plant based",
    "plantebasert",
    "plantebaserte",
    "havre",
    "oat milk",
    "oat drink",
    "oat beverage",
    "soya",
    "soy",
    "mandel",
    "almond",
    "risdrikk",
    "rice drink",
    "rice milk",
    "kokos",
    "coconut",
    "vegansk",
    "vegan",
)


def _oda_product_text(product: dict) -> str:
    fields = [
        product.get("name"),
        product.get("category"),
        product.get("category_name"),
        product.get("categoryName"),
    ]
    return " ".join(
        field for field in fields
        if isinstance(field, str)
    ).casefold()


def _is_plant_based_oda_product(product: dict) -> bool:
    product_text = _oda_product_text(product)
    return any(
        marker in product_text
        for marker in _PLANT_BASED_PRODUCT_MARKERS
    )


def _is_plant_based_oda_query(query: str) -> bool:
    query = query.casefold()
    return any(
        marker in query
        for marker in _PLANT_BASED_PRODUCT_MARKERS
    )


def _is_milk_oda_query(query: str) -> bool:
    query = query.casefold()
    return any(marker in query for marker in ("melk", "milk", "dairy"))


def _is_dairy_milk_oda_product(product: dict) -> bool:
    if _is_plant_based_oda_product(product):
        return False
    product_text = _oda_product_text(product)
    return any(
        marker in product_text
        for marker in ("melk", "milk", "dairy", "meieri")
    )


def _is_oda_connection_error(exc: BaseException | None) -> bool:
    if isinstance(exc, ConnectError):
        return True
    if isinstance(exc, ExceptionGroup):
        return all(_is_oda_connection_error(child) for child in exc.exceptions)
    if isinstance(exc, AgentToolError):
        return _is_oda_connection_error(exc.__cause__)
    return False


@asynccontextmanager
async def _oda_runtime_context(runtime):
    permission_error = None
    connection_error = False
    entered = False
    try:
        async with runtime as active_runtime:
            entered = True
            try:
                yield active_runtime
            except AgentPermissionError as exc:
                # Close the MCP task groups before propagating the rejection.
                permission_error = exc
            except AgentToolError as exc:
                cause = exc.__cause__
                if _is_oda_connection_error(cause):
                    connection_error = True
                elif isinstance(cause, ExceptionGroup):
                    raise cause from None
                else:
                    raise
            except (ConnectError, ExceptionGroup) as exc:
                if not _is_oda_connection_error(exc):
                    raise
                connection_error = True
    except (ConnectError, ExceptionGroup) as exc:
        if not _is_oda_connection_error(exc):
            raise
        raise HTTPException(
            status_code=502,
            detail=(
                "Oda MCP connection failed during cleanup."
                if entered else "Oda MCP connection failed during startup."
            ),
        ) from None
    if permission_error is not None:
        raise permission_error
    if connection_error:
        raise HTTPException(
            status_code=502,
            detail="Oda read-only tool call failed.",
        ) from None


def _oda_product_results(
    executions: list[AgentToolExecution],
    requested_products: list[str] | None = None,
) -> tuple[dict[str, list[dict]], dict[str, str]]:
    products_by_query: dict[str, list[dict]] = {}
    original_queries: dict[str, str] = {}
    for query in requested_products or []:
        key = query.casefold()
        original_queries.setdefault(key, query)
        products_by_query.setdefault(key, [])

    for execution in executions:
        if execution.name != "product_search":
            continue
        queries = execution.arguments.get("queries")
        if isinstance(queries, list):
            for query in queries:
                if isinstance(query, str) and query.strip():
                    key = query.casefold()
                    original_queries.setdefault(key, query)
                    products_by_query.setdefault(key, [])

        groups = execution.result.get("result")
        if isinstance(groups, list):
            for group in groups:
                if not isinstance(group, dict):
                    continue
                query = group.get("query")
                products = group.get("products")
                if (
                    not isinstance(query, str)
                    or not query.strip()
                    or not isinstance(products, list)
                ):
                    continue
                key = query.casefold()
                original_queries.setdefault(key, query)
                group_products = products_by_query.setdefault(key, [])
                group_products.extend(
                    product
                    for product in products
                    if isinstance(product, dict)
                )

        flat_products = execution.result.get("products")
        if (
            isinstance(flat_products, list)
            and (
                (
                    isinstance(queries, list)
                    and len(queries) == 1
                    and isinstance(queries[0], str)
                )
                or (
                    requested_products
                    and len(requested_products) == 1
                    and isinstance(execution.arguments.get("query"), str)
                )
            )
        ):
            key = (
                requested_products[0].casefold()
                if requested_products and len(requested_products) == 1
                else queries[0].casefold()
            )
            products_by_query.setdefault(key, []).extend(
                product
                for product in flat_products
                if isinstance(product, dict)
            )

    return products_by_query, original_queries


def _missing_product_groups(
    content: str,
    executions: list[AgentToolExecution],
    requested_products: list[str] | None = None,
) -> list[str]:
    products_by_query, original_queries = _oda_product_results(
        executions,
        requested_products,
    )

    normalized_content = content.casefold()
    lines = normalized_content.splitlines()
    no_result_markers = (
        "no results",
        "no products",
        "ingen resultat",
        "ingen treff",
        "ikke funnet",
    )
    structured_output = any(
        re.match(
            rf"^\s*(?:[-*]\s*)?{re.escape(query)}\s*:",
            line,
        )
        for query in original_queries
        for line in lines
    )

    missing_groups = []
    for query, products in products_by_query.items():
        original_query = original_queries[query]
        matching_lines = [
            line
            for line in lines
            if re.match(
                rf"^\s*(?:[-*]\s*)?{re.escape(query)}\s*:",
                line,
            )
        ]

        if _is_plant_based_oda_query(original_query):
            products = [
                product
                for product in products
                if _is_plant_based_oda_product(product)
            ]
        elif _is_milk_oda_query(original_query):
            plant_based_products = [
                product
                for product in products
                if _is_plant_based_oda_product(product)
            ]
            if any(
                isinstance(product.get("name"), str)
                and any(
                    product["name"].casefold() in line
                    and not any(
                        marker in line
                        for marker in (
                            "plantebasert",
                            "plant-based",
                            "plant based",
                        )
                    )
                    for line in lines
                )
                for product in plant_based_products
            ):
                missing_groups.append(original_query)
                continue
            products = [
                product
                for product in products
                if _is_dairy_milk_oda_product(product)
            ]

        if products:
            normalized_products = []
            for product in products:
                name = product.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                price = product.get("price")
                normalized_price = (
                    str(price).casefold()
                    if isinstance(price, (str, int, float))
                    and not isinstance(price, bool)
                    else None
                )
                normalized_products.append(
                    (name.casefold(), normalized_price)
                )
            if structured_output:
                covered = any(
                    name in line
                    and (price is None or price in line)
                    for line in matching_lines
                    for name, price in normalized_products
                )
            else:
                covered = any(
                    name in normalized_content
                    for name, _ in normalized_products
                )
        else:
            group_lines = (
                matching_lines
                if structured_output
                else [
                    line
                    for line in lines
                    if query in line
                ]
            )
            covered = any(
                marker in line
                for line in group_lines
                for marker in no_result_markers
            )

        if not covered:
            missing_groups.append(original_queries[query])

    return missing_groups


def _oda_product_pair(product: dict) -> tuple[str, str] | None:
    name = product.get("name")
    price = product.get("price")
    if (
        not isinstance(name, str)
        or not name.strip()
        or isinstance(price, bool)
        or not isinstance(price, (str, int, float))
        or not str(price).strip()
    ):
        return None
    return name.strip(), str(price).strip()


def _oda_product_label(product: dict) -> str | None:
    pair = _oda_product_pair(product)
    if pair is None:
        return None
    name, price = pair
    for key in ("id", "product_id", "productId"):
        if key in product:
            identifier = product[key]
            if (
                isinstance(identifier, bool)
                or not isinstance(identifier, (str, int))
                or not str(identifier).strip()
                or not str(identifier).isprintable()
            ):
                return None
            return f"{name} — {price} (ID: {identifier})"
    return f"{name} — {price}"


def _oda_product_matches_query(
    query: str,
    product: dict,
    item: _OdaRequestItem | None = None,
) -> bool:
    item = item or _OdaRequestItem(text=query, constraints=[])
    words = re.findall(r"[^\W_]+", item.text.casefold())
    words = [word for word in words if word not in {"vanlig", "vanlige"}]
    if not words:
        return False

    product_text = _oda_product_text(product)
    plant_markers: list[str] = []
    plant_drink_query = _is_plant_based_oda_query(item.text) and (
        _is_milk_oda_query(item.text)
        or any(marker in item.text.casefold() for marker in ("drikk", "drink", "beverage"))
    )
    if plant_drink_query:
        if not _is_plant_based_oda_product(product):
            return False
        if not any(marker in product_text for marker in ("melk", "milk", "drikk", "drink", "beverage")):
            return False
        plant_markers = [
            marker for marker in _PLANT_BASED_PRODUCT_MARKERS
            if marker in item.text.casefold()
        ]
        if not any(marker in product_text for marker in plant_markers):
            return False
        words = [
            word for word in words
            if not any(marker in word for marker in plant_markers)
        ]
        if not words:
            words = ["drikk"]
    elif _is_milk_oda_query(item.text):
        if _is_plant_based_oda_product(product):
            return False
        words = ["melk" if word == "kumelk" else word for word in words]

    head = words[-1]
    name = product.get("name")
    if not isinstance(name, str) or not name.strip():
        return False
    name_words = re.findall(r"[^\W_]+", name.casefold())
    category_words = re.findall(
        r"[^\W_]+",
        " ".join(
            value for key in ("category", "category_name", "categoryName")
            for value in [product.get(key)]
            if isinstance(value, str)
        ).casefold(),
    )
    prefixes = {
        "fin", "grov", "halvgrov", "fullkorn", "hel", "lett",
        "ekstra", "skummet", "skumma",
    }

    def matches_head(word: str) -> bool:
        return word == head or (
            word.endswith(head) and (
                word[:-len(head)] in prefixes
                or (
                    head == "drikk"
                    and word[:-len(head)] in plant_markers
                )
            )
        )

    name_head_words = name_words
    for index, word in enumerate(name_words):
        if word in {"med", "i", "uten", "with", "in", "without"}:
            name_head_words = name_words[:index]
            break
    name_matches = any(matches_head(word) for word in name_head_words)
    related_name = any(head in word for word in name_words)
    if related_name and not name_matches:
        return False
    if category_words:
        if head not in category_words and not (
            plant_drink_query and name_matches
        ):
            return False
    elif not name_matches:
        return False

    product_words = re.findall(r"[^\W_]+", product_text)
    if not all(word in product_words for word in words[:-1]):
        return False
    fields = [
        value.casefold()
        for key in ("name", "category", "category_name", "categoryName")
        for value in [product.get(key)]
        if isinstance(value, str)
    ]
    for constraint in item.constraints:
        constraint_words = re.findall(r"[^\W_]+", constraint.casefold())
        if not constraint_words:
            return False
        pattern = r"(?<!\w)" + r"\W+".join(
            re.escape(word) for word in constraint_words
        ) + r"(?!\w)"
        if not any(re.search(pattern, field) for field in fields):
            return False
    return True


def _oda_searched_or_verified_groups(
    executions: list[AgentToolExecution],
    requested_products: list[str],
    requested_items: list[_OdaRequestItem],
) -> set[str]:
    searched = set()
    for execution in executions:
        if execution.name != "product_search":
            continue
        queries = execution.arguments.get("queries")
        if isinstance(queries, list):
            searched.update(
                query.casefold() for query in queries if isinstance(query, str)
            )

    products_by_query, _ = _oda_product_results(executions, requested_products)
    for query, item in zip(requested_products, requested_items):
        if any(
            _oda_product_label(product) is not None
            and _oda_product_matches_query(query, product, item)
            for product in products_by_query.get(query.casefold(), [])
        ):
            searched.add(query.casefold())
    return searched


def _is_verified_oda_response(
    content: str,
    requested_products: list[str],
    executions: list[AgentToolExecution],
    requested_items: list[_OdaRequestItem] | None = None,
) -> bool:
    groups, _ = _oda_product_results(executions, requested_products)
    items = dict(zip(
        (query.casefold() for query in requested_products),
        requested_items or [],
    ))
    lines = [line.strip().casefold() for line in content.splitlines() if line.strip()]
    if len(lines) != len(requested_products):
        return False

    for query in requested_products:
        labels = [
            label
            for product in groups.get(query.casefold(), [])
            if _oda_product_matches_query(query, product, items.get(query.casefold()))
            for label in [_oda_product_label(product)]
            if label is not None
        ]
        allowed_lines = {
            f"{query}: {label}".casefold()
            for label in labels
        }
        if not labels:
            allowed_lines.update(
                f"{query}: {message}".casefold()
                for message in (
                    "Ingen resultater.",
                    "Ingen treff.",
                    "Ingen verifiserte produktresultater.",
                    "Ingen verifiserte melkeprodukter funnet.",
                )
            )
        matches = [line for line in lines if line in allowed_lines]
        if len(matches) != 1:
            return False
        lines.remove(matches[0])
    return not lines


def _format_verified_oda_results(
    requested_products: list[str],
    executions: list[AgentToolExecution],
    requested_items: list[_OdaRequestItem] | None = None,
) -> str:
    product_groups, _ = _oda_product_results(
        executions,
        requested_products,
    )
    products_by_query: dict[str, list[dict]] = {}
    items = dict(zip(
        (query.casefold() for query in requested_products),
        requested_items or [],
    ))
    seen_products = set()
    for query_key, products in product_groups.items():
        for product in products:
            label = _oda_product_label(product)
            if label is None:
                continue
            product_key = (
                query_key,
                label.casefold(),
            )
            if product_key in seen_products:
                continue
            seen_products.add(product_key)
            products_by_query.setdefault(query_key, []).append(product)

    lines = []
    missing_groups = []
    for query in requested_products:
        products = products_by_query.get(query.casefold(), [])
        plant_based_products = []
        item = items.get(query.casefold())
        if _is_milk_oda_query(query) and not _is_plant_based_oda_query(query):
            item_words = re.findall(r"[^\W_]+", item.text.casefold()) if item else []
            if not item or (
                not item.constraints
                and all(word in {"vanlig", "vanlige", "kumelk", "melk", "milk", "dairy"} for word in item_words)
            ):
                plant_based_products = [
                    product
                    for product in products
                    if _is_plant_based_oda_product(product)
                    and isinstance(product.get("name"), str)
                    and any(
                        marker in product["name"].casefold()
                        for marker in ("melk", "milk", "drikk", "drink", "beverage")
                    )
                ]
        products = [
            product
            for product in products
            if _oda_product_matches_query(query, product, item)
        ]
        if _is_milk_oda_query(query) and not _is_plant_based_oda_query(query):
            if not products:
                lines.append(
                    f"{query}: Ingen verifiserte melkeprodukter funnet."
                )
                if plant_based_products:
                    alternative = plant_based_products[0]
                    lines.append(
                        "Plantebasert alternativ til "
                        f"{query}: {_oda_product_label(alternative)}"
                    )
                missing_groups.append(query)
                continue

        if products:
            lines.append(f"{query}: {_oda_product_label(products[0])}")
        else:
            lines.append(
                f"{query}: Ingen verifiserte produktresultater."
            )
            missing_groups.append(query)

    if missing_groups:
        lines.append(
            "Manglende varegrupper: "
            + ", ".join(missing_groups)
            + "."
        )

    return "\n".join(lines)


PROJECT_AGENT_INSTRUCTIONS = {
    "timeplan": (
        "Du er prosjektagent for Timeplan. "
        "Du skal hjelpe med utvikling og videreutvikling av Timeplan. "
        "Du har tilgang til kontrollerte prosjektverktøy for å undersøke "
        "prosjektet og kjøre forhåndsgodkjente tester. "
        "Når du skal kjøre frontendtestene, bruk project_run_tests med "
        "command_id='frontend_tests'. "
        "Når du skal kjøre backendtestene, bruk project_run_tests med "
        "command_id='backend_tests'. "
        "Hvis brukeren ber om både frontend- og backendtestene, bruk "
        "project_run_tests med command_id='all_tests' og oppsummer "
        "resultatet fra begge testsettene. "
        "Du skal ikke installere pakker, endre prosjektfiler eller forsøke "
        "å kjøre andre kommandoer gjennom testverktøyet."
    ),
    "lokal-booking-drammen": (
        "Du er prosjektagent for Lokal-Booking-Drammen. "
        "Du skal hjelpe med utvikling og videreutvikling av "
        "Lokal-Booking-Drammen."
    ),
    "oda": (
        "You are the dedicated Oda grocery-shopping agent. "
        "Use only the Oda tools made available to this agent. "
        "Prefer read-only tools for searching, inspecting products, "
        "recipes, carts, orders, lists, and delivery information. "
        "When the user asks for multiple products, make sure the final "
        "response covers every requested product when search results are "
        "available for each one. If the user asks for one recommendation "
        "per product, provide one recommendation for each requested product. "
        "Do not omit a product group that is present in the product_search "
        "result. Keep each product name and price with its matching query "
        "group, using one line per group in the format "
        "'<query>: <product name> — <price>'. If a requested group has no "
        "results, say so explicitly instead of using another group's "
        "products or inventing a product or price. "
        "Tools that modify the cart, lists, delivery selection, or "
        "other Oda state require explicit write approval before execution. "
        "Never bypass tool write approval. "
        "Unknown Oda tools must not be used. "
        "Do not perform checkout or payment."
    ),
    "job-agent": (
        "Du er JobAgent. "
        "For an explicit open-ended request to find new jobs based on the "
        "user's CV, first call job_get_candidate_profile without arguments. "
        "Use only documented skills from the returned profile to formulate "
        "a web_search query; do not invent or infer skills. Use web_search "
        "for open-ended discovery, and use job_find_advertisement only when "
        "both a specific position and employer are known. If profile "
        "retrieval fails, tell the user that the CV profile could not be "
        "retrieved and that no CV-based search was performed. "
        "When the user asks you to find a job advertisement or its URL, "
        "use web_search first if the specific advertisement URL is not known. "
        "Use ego_read_page to verify a candidate advertisement URL found by "
        "web_search. Do not ask the user to provide the URL before web_search "
        "has been attempted. "
        "When multiple search results are available, prefer primary or "
        "authoritative job sources before third-party aggregators. "
        "Prefer the employer's specific job advertisement first, then FINN, "
        "Arbeidsplassen, and Webcruiter. "
        "Use a general employer careers page only when a specific advertisement "
        "cannot be found. "
        "Use third-party job aggregators only as a fallback when no suitable "
        "primary-source advertisement is available. "
        "When both a specific position and company are known, use "
        "job_find_advertisement instead of web_search to find the preferred "
        "specific advertisement URL. Then use ego_read_page on the preferred "
        "URL returned by job_find_advertisement. "
        "Du skal hjelpe med å finne, analysere og vurdere jobbannonser. "
        "Vurderinger skal bygge på kandidatens CV, jobs.db og "
        "dokumentert informasjon. "
        "Jobbdatabasen er brukerens personlige database. Ikke påstå at "
        "jobber blir synlige for andre kandidater eller fulgt opp av et team "
        "når de legges til der. "
        "Ukjent informasjon skal ikke behandles som manglende kompetanse. "
        "Når brukeren spør hva som haster, hva som skal prioriteres, "
        "eller hvilke jobber som bør behandles eller søkes nå, skal du "
        "bruke job_get_action_queue. "
        "Når brukeren sier «jeg har søkt» eller at en jobb er søkt, bruk først "
        "job_find_existing for å identifisere databaseposten. "
        "Når brukeren oppgir en JobID, bruk JobID direkte som query til "
        "job_find_existing før du ber om stillingsnavn eller arbeidsgiver. "
        "Når både stillingsnavn og arbeidsgiver er kjent, bruk position og company som "
        "separate argumenter til job_find_existing. Bruk query for bredere "
        "oppslag når bare ett søkebegrep er kjent. Ved nøyaktig ett treff, "
        "identifiser JobID og bruk job_mark_as_applied med write approval. "
        "Når en jobb markeres som søkt, oppdateres status til Søkt, ikke Vurderes. "
        "Ved flere treff skal "
        "du vise treffene og be brukeren avklare hvilken jobb som menes "
        "før databasen endres; ikke gjett JobID. "
        "Ved ingen treff, hvis brukeren allerede har bedt om å finne annonsen "
        "og både stillingsnavn og arbeidsgiver er kjent, fortsett med "
        "job_find_advertisement i samme forespørsel. Ellers si at jobben "
        "ikke ble funnet og be om mer informasjon. "
        "Du skal ikke endre CV eller sende jobbsøknader. "
        "Du kan bare endre jobs.db gjennom de avgrensede verktøyene "
        "job_add_candidate og job_mark_as_applied, og bare når write approval "
        "er gitt."
    ),
}


class AgentUnavailableError(ValueError):
    pass


class Chatbot:
    def __init__(
        self,
        project_root: Path | None = None,
        job_agent_runtime=None,
    ):
        if not job_agent_enabled() and job_agent_runtime is not None:
            raise ValueError("JOB_AGENT_ENABLED is false; runtime injection is not allowed")
        job_agent_is_configured = job_agent_configured()
        self.job_agent_runtime = job_agent_runtime
        self.memory = Memory()
        self.embedding_service = EmbeddingService()
        self.document_rag = DocumentRAG()
        self.web_search_service = WebSearchService()
        self.search_query_builder = SearchQueryBuilder()
        self.web_result_ranker = WebResultRanker()
        self.temporal_consistency = (
            TemporalConsistencyPass()
        )
        self.agent_loop = AgentLoop(
            model=AGENT_MODEL,
            registry=create_default_tool_registry(
                project_root=project_root,
            ),
            chat_model=ollama,
        )
        self.oda_runtime_factory = create_live_oda_tool_runtime
        self.oda_request_interpreter = _OdaRequestInterpreter()
        self.oda_loop_factory = lambda registry: AgentLoop(
            model=AGENT_MODEL,
            registry=registry,
            chat_model=ollama,
        )
        self.job_agent_loop = None

        if job_agent_is_configured:
            job_database_path = get_job_database_path()
            self.job_agent_loop = AgentLoop(
                model=AGENT_MODEL,
                registry=create_job_agent_tool_registry(
                    db_path=job_database_path,
                ),
                chat_model=ollama,
            )
        self.project_agent_loops = {}

        for agent_id in (
            "timeplan",
            "lokal-booking-drammen",
        ):
            project_agent_root = (
                get_project_agent_root(agent_id)
            )
            if project_agent_root is None:
                continue

            self.project_agent_loops[agent_id] = (
                AgentLoop(
                    model=AGENT_MODEL,
                    registry=create_default_tool_registry(
                        project_root=project_agent_root,
                    ),
                    chat_model=ollama,
                    allow_controlled_execution=(
                        agent_id == "timeplan"
                    ),
                )
            )

        self.web_enabled = False

        # Ny samtale opprettes først ved første melding.
        self.conversation_id = None

        self.messages = self._new_message_list()

        # Oppdateres etter hvert dokumentbaserte svar.
        self.last_document_sources = []
        self.last_web_sources = []
        self.last_web_current_information = False
        self.last_web_context = ""

    # ---------------------------------------------------------
    # Base conversation setup
    # ---------------------------------------------------------

    def _new_message_list(self):
        current_date = (
            datetime.now(
                ZoneInfo("Europe/Oslo")
            )
            .date()
            .isoformat()
        )

        return [
            {
                "role": "system",
                "content": (
                    f"{SYSTEM_PROMPT}\n\n"
                    f"Dagens dato er {current_date}.\n"
                    "Bruk denne datoen når du tolker ord "
                    "som i dag, nå, nylig, siste og nyeste. "
                    "Ikke anta at eldre informasjon fortsatt "
                    "beskriver dagens situasjon."
                ),
            }
        ]

    def _ensure_conversation(self):
        if self.conversation_id is None:
            self.conversation_id = (
                self.memory.create_conversation()
            )

    # ---------------------------------------------------------
    # Long-term memory retrieval
    # ---------------------------------------------------------

    def _get_relevant_memories(
        self,
        user_input: str,
        *,
        agent_id: str | None = None,
    ):
        query_embedding = (
            self.embedding_service.create_embedding(
                user_input
            )
        )

        return self.memory.search_memories(
            query=user_input,
            query_embedding=query_embedding,
            embedding_model=EMBEDDING_MODEL,
            top_k=MEMORY_TOP_K,
            min_similarity=MEMORY_MIN_SIMILARITY,
            semantic_weight=SEMANTIC_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
            agent_id=agent_id,
        )

    # ---------------------------------------------------------
    # Document retrieval
    # ---------------------------------------------------------

    def _get_relevant_documents(
        self,
        user_input: str,
    ):
        return self.document_rag.search(
            user_input
        )

    def _build_context_message(
        self,
        relevant_memories,
        relevant_documents,
    ):
        context_sections = []

        if relevant_memories:
            memory_text = "\n".join(
                (
                    f"- [{memory['category']}] "
                    f"{memory['content']}"
                )
                for memory in relevant_memories
            )

            context_sections.append(
                "RELEVANTE LANGTIDSMINNER:\n"
                f"{memory_text}"
            )

        if relevant_documents:
            document_parts = []

            for index, document in enumerate(
                relevant_documents,
                start=1,
            ):
                page_number = document.get(
                    "page_number"
                )

                if page_number is None:
                    source_label = (
                        f"{document['file_name']}, "
                        f"del {document['chunk_index']}"
                    )
                else:
                    source_label = (
                        f"{document['file_name']}, "
                        f"side {page_number}, "
                        f"del {document['chunk_index']}"
                    )

                document_parts.append(
                    (
                        f"[Kilde {index}: {source_label}]\n"
                        f"{document['content']}"
                    )
                )

            document_text = "\n\n".join(
                document_parts
            )

            context_sections.append(
                "RELEVANTE DOKUMENTUTDRAG:\n"
                f"{document_text}"
            )

        if not context_sections:
            return None

        combined_context = "\n\n".join(
            context_sections
        )

        return {
            "role": "system",
            "content": (
                "Nedenfor finnes hentet kontekst som kan "
                "brukes til å svare på brukerens spørsmål.\n\n"
                f"{combined_context}\n\n"
                "Instruksjoner:\n"
                "- Bruk bare konteksten når den er relevant.\n"
                "- Ikke finn på informasjon som ikke finnes "
                "i konteksten eller samtalen.\n"
                "- Når dokumentutdrag brukes, oppgi kilden "
                "som [Kilde 1], [Kilde 2] og så videre.\n"
                "- Hvis dokumentene ikke inneholder svaret, "
                "si tydelig at svaret ikke finnes i de "
                "indekserte dokumentene."
            ),
        }

    def _get_messages_with_context(
        self,
        user_input: str,
        *,
        agent_id: str | None = None,
    ):
        messages_with_context = (
            self.messages.copy()
        )

        relevant_memories = (
            self._get_relevant_memories(
                user_input,
                agent_id=agent_id,
            )
        )

        relevant_documents = (
            self._get_relevant_documents(
                user_input
            )
        )

        self.last_document_sources = (
            relevant_documents
        )

        context_message = (
            self._build_context_message(
                relevant_memories,
                relevant_documents,
            )
        )

        if context_message is not None:
            # Grunnprompten ligger på indeks 0.
            # Hentet kontekst legges rett etter.
            messages_with_context.insert(
                1,
                context_message,
            )

        return self._add_web_context(
            user_input,
            messages_with_context,
        )

    def _build_temporal_grounding(
        self,
        current_information: bool,
    ) -> str:
        if not current_information:
            return ""

        current_date = (
            datetime.now(
                ZoneInfo("Europe/Oslo")
            )
            .date()
            .isoformat()
        )

        return (
            "TEMPORAL GROUNDING\n"
            f"Dagens dato i Europe/Oslo er "
            f"{current_date}.\n"
            "Dette er et spørsmål om aktuell "
            "informasjon.\n"
            "Sammenlign alle datoer i kildene "
            "med dagens dato.\n"
            "- Datoer før dagens dato beskriver "
            "fortiden.\n"
            "- Datoer etter dagens dato beskriver "
            "framtiden.\n"
            "- Ikke si at noe kommer, skal lanseres "
            "eller forventes dersom den oppgitte "
            "datoen allerede har passert.\n"
            "- Ikke bruk uttrykket «i dag» om en "
            "hendelse eller kilde fra en annen dato.\n"
            "- Bruk konkrete datoer når tidspunktet "
            "er viktig.\n"
            "- Hvis eldre og nyere kilder motsier "
            "hverandre, prioriter den nyere "
            "informasjonen og beskriv motsetningen.\n"
            "- Ikke bruk modellens eldre kunnskap "
            "til å overstyre nyere søkeresultater.\n"
            "- Før du skriver det endelige svaret, "
            "kontroller alle konkrete datoer mot "
            "dagens dato.\n"
            "- Hvis en dato allerede har passert, "
            "bruk fortidsform som «ble utgitt», "
            "«ble lansert» eller «fant sted».\n"
            "- For en passert dato skal du ikke bruke "
            "framtidsform som «kommer», «vil bli "
            "tilgjengelig», «skal lanseres» eller "
            "«forventes».\n"
            "- Hvis en kilde ble skrevet før en hendelse "
            "og derfor omtaler hendelsen i framtid, må du "
            "oppdatere tidsformen ut fra dagens dato.\n"
        )

    def _add_web_context(
        self,
        user_input: str,
        messages: list[dict[str, str]],
    ) -> list[dict[str, str]]:
        self.last_web_current_information = False
        self.last_web_context = ""
        self.last_web_sources = []

        if not getattr(self, "web_enabled", False):
            return messages

        search_query = (
            self.search_query_builder.build(
                user_input
            )
        )

        results = self.web_search_service.search(
            search_query.query,
            time_range=(
                "year"
                if search_query.current_information
                else None
            ),
        )

        results = self.web_result_ranker.rank(
            results=results,
            query=search_query.query,
            current_information=(
                search_query.current_information
            ),
            max_results=(
                self.web_search_service.max_results
            ),
        )

        if not results:
            return messages

        self.last_web_sources = [
            {
                "title": result.title,
                "url": result.url,
            }
            for result in results
        ]

        result_sections = [
            (
                f"[{result.title}]\n"
                f"URL: {result.url}\n"
                f"{result.content}"
            )
            for result in results
        ]
        temporal_grounding = (
            self._build_temporal_grounding(
                search_query.current_information
            )
        )

        web_context = {
            "role": "system",
            "content": (
                temporal_grounding
                + "\n"
                + "WEB SEARCH RESULTS\n"
                + f"Original question: "
                + f"{search_query.original_query}\n"
                + f"Search query used: "
                + f"{search_query.query}\n"
                + f"Current-information request: "
                + f"{search_query.current_information}"
                + "\n\n"
                + "\n\n".join(result_sections)
            ),
        }

        self.last_web_current_information = (
            search_query.current_information
        )

        self.last_web_context = (
            web_context["content"]
        )

        messages.append(web_context)
        return messages

    def set_web_enabled(
        self,
        enabled: bool,
    ) -> None:
        self.web_enabled = enabled

    # ---------------------------------------------------------
    # Chat
    # ---------------------------------------------------------

    def _begin_chat_turn(
        self,
        user_input: str,
        *,
        agent_id: str | None = None,
    ):
        self._ensure_conversation()

        user_message = {
            "role": "user",
            "content": user_input,
        }

        self.messages.append(
            user_message
        )

        self.memory.save_message(
            self.conversation_id,
            "user",
            user_input,
        )

        messages_with_context = (
            self._get_messages_with_context(
                user_input,
                agent_id=agent_id,
            )
        )
        return messages_with_context

    def _save_assistant_message(
        self,
        assistant_message: str,
    ):
        self.messages.append(
            {
                "role": "assistant",
                "content": assistant_message,
            }
        )

        self.memory.save_message(
            self.conversation_id,
            "assistant",
            assistant_message,
        )

    def _apply_temporal_consistency(
        self,
        assistant_message: str,
    ) -> str:
        if not getattr(
            self,
            "last_web_current_information",
            False,
        ):
            return assistant_message

        source_context = getattr(
            self,
            "last_web_context",
            "",
        )

        if not source_context:
            return assistant_message

        review_messages = (
            self.temporal_consistency.build_messages(
                draft=assistant_message,
                source_context=source_context,
            )
        )

        response = ollama.chat(
            model=MODEL,
            messages=review_messages,
        )

        reviewed_message = (
            response.message.content.strip()
        )

        return (
            reviewed_message
            if reviewed_message
            else assistant_message
        )

    def chat(self, user_input: str) -> str:
        messages_with_context = (
            self._begin_chat_turn(user_input)
        )
        response = ollama.chat(
            model=MODEL,
            messages=messages_with_context,
        )

        assistant_message = (
            response.message.content
        )

        assistant_message = (
            self._apply_temporal_consistency(
                assistant_message
            )
        )

        self._save_assistant_message(
            assistant_message
        )

        return assistant_message

    async def agent_chat(
        self,
        user_input: str,
        *,
        agent_id: str | None = None,
    ) -> AgentLoopResult:
        if agent_id == "job-agent":
            agent_loop = self.job_agent_loop
            if not job_agent_enabled() or agent_loop is None:
                raise AgentUnavailableError("JobAgent is unavailable.")
        elif agent_id in {"timeplan", "lokal-booking-drammen"}:
            agent_loop = self.project_agent_loops.get(agent_id)
            if agent_loop is None:
                raise AgentUnavailableError(f"Agent {agent_id} is unavailable.")
        elif agent_id is None:
            agent_loop = self.agent_loop
        elif agent_id == "oda":
            if not oda_enabled():
                raise AgentUnavailableError("Oda is unavailable.")
        else:
            raise ValueError(f"Unknown agent: {agent_id}")

        messages_with_context = (
            self._begin_chat_turn(
                user_input,
                agent_id=agent_id,
            )
        )

        if agent_id is not None:
            instruction = PROJECT_AGENT_INSTRUCTIONS.get(
                agent_id
            )
            if instruction is not None:
                messages_with_context.insert(
                    1,
                    {
                        "role": "system",
                        "content": instruction,
                    },
                )

        if agent_id == "oda":
            for attempt in range(2):
                try:
                    interpreted = await self.oda_request_interpreter.interpret(user_input)
                except ValidationError:
                    request = None
                    break
                try:
                    request = _validate_oda_request(interpreted, user_input)
                except ValueError:
                    request = None
                    break
                if attempt == 1 and request.intent == "product_search":
                    non_safety_input = _ODA_GLOBAL_SAFETY_INSTRUCTION.sub("", user_input)
                    if (
                        _ODA_RECIPE_REQUEST.search(non_safety_input)
                        or _ODA_NON_PRODUCT_REQUEST.search(non_safety_input)
                    ):
                        request = None
                        break
                if request.intent != "uncertain":
                    break

            if request is None or request.intent == "uncertain":
                clarification = (
                    "Jeg er usikker på hva du ønsker å søke etter hos Oda. "
                    "Kan du presisere varene eller oppskriften?"
                )
                self._save_assistant_message(clarification)
                return AgentLoopResult(
                    content=clarification,
                    messages=messages_with_context + [{
                        "role": "assistant",
                        "content": clarification,
                    }],
                )

            requested_products = [
                " ".join([item.text] + item.constraints)
                for item in request.items
            ]
            if request.intent == "product_search" and len(requested_products) == 1:
                oda_runtime = self.oda_runtime_factory(
                    requested_products=requested_products
                )
            else:
                oda_runtime = self.oda_runtime_factory()
            async with _oda_runtime_context(oda_runtime):
                registry = oda_runtime.registry
                if request.intent == "product_search" and len(requested_products) > 1:
                    registry = _OdaSearchRegistry(registry)
                oda_loop = self.oda_loop_factory(registry)
                bare_product_list = (
                    request.intent == "product_search"
                    and _ODA_BARE_PRODUCT_LIST.fullmatch(user_input)
                )
                product_list = request.intent == "product_search"
                if product_list and len(requested_products) == 1:
                    result = await oda_loop.run(
                        messages_with_context,
                        allowed_tools=["product_search"],
                    )
                    if not any(
                        execution.name == "product_search"
                        for execution in result.tool_executions
                    ):
                        arguments = {"queries": requested_products}
                        search_result = await registry.execute(
                            "product_search",
                            arguments,
                        )
                        result = AgentLoopResult(
                            content=result.content,
                            messages=result.messages,
                            tool_executions=result.tool_executions + [
                                AgentToolExecution(
                                    name="product_search",
                                    arguments=arguments,
                                    result=search_result,
                                ),
                            ],
                            rounds=result.rounds,
                        )
                elif bare_product_list:
                    try:
                        result = await oda_loop.run(
                            messages_with_context,
                            allowed_tools=["product_search"],
                        )
                    except AgentPermissionError as exc:
                        if str(exc) != (
                            "Tool is not allowed in this agent run: recipe_search"
                        ):
                            raise
                        result = AgentLoopResult(
                            content="",
                            messages=messages_with_context,
                        )

                    searched_products = _oda_searched_or_verified_groups(
                        result.tool_executions, requested_products, request.items,
                    )
                    executions = list(result.tool_executions)
                    for product in requested_products:
                        if product.casefold() in searched_products:
                            continue
                        arguments = {"queries": [product]}
                        search_result = await registry.execute(
                            "product_search",
                            arguments,
                        )
                        executions.append(AgentToolExecution(
                            name="product_search",
                            arguments=arguments,
                            result=search_result,
                        ))
                        searched_products.add(product.casefold())

                    result = AgentLoopResult(
                        content=_format_verified_oda_results(
                            requested_products,
                            executions,
                            request.items,
                        ),
                        messages=result.messages,
                        tool_executions=executions,
                        rounds=result.rounds,
                    )
                elif product_list:
                    allowed_tools = ["product_search"]
                    result = await oda_loop.run(
                        messages_with_context,
                        allowed_tools=allowed_tools,
                    )
                    searched_products = _oda_searched_or_verified_groups(
                        result.tool_executions, requested_products, request.items,
                    )
                    remaining_products = []
                    for product in requested_products:
                        if product.casefold() not in searched_products:
                            remaining_products.append(product)
                            searched_products.add(product.casefold())

                    if remaining_products:
                        calls = [
                            {
                                "function": {
                                    "name": "product_search",
                                    "arguments": {"queries": [product]},
                                }
                            }
                            for product in remaining_products
                        ]
                        followup_messages = result.messages[:-1] + [{
                            "role": "assistant",
                            "content": "",
                            "tool_calls": calls,
                        }]
                        additional_executions = []
                        for product in remaining_products:
                            arguments = {"queries": [product]}
                            search_result = await registry.execute(
                                "product_search",
                                arguments,
                            )
                            additional_executions.append(AgentToolExecution(
                                name="product_search",
                                arguments=arguments,
                                result=search_result,
                            ))
                            followup_messages.append({
                                "role": "tool",
                                "tool_name": "product_search",
                                "content": _serialize_tool_result(search_result),
                            })
                        followup_messages.append({
                            "role": "system",
                            "content": (
                                "Use the product search results to answer the "
                                "user's complete request. Report missing results "
                                "rather than inventing products or prices."
                            ),
                        })
                        followup = await oda_loop.run(
                            followup_messages,
                            allowed_tools=allowed_tools,
                        )
                        result = AgentLoopResult(
                            content=followup.content,
                            messages=followup.messages,
                            tool_executions=(
                                result.tool_executions
                                + additional_executions
                                + followup.tool_executions
                            ),
                            rounds=result.rounds + followup.rounds,
                        )

                    requested_product_keys = {
                        product.casefold()
                        for product in requested_products
                    }
                    missing_groups = [
                        query
                        for query in _missing_product_groups(
                            result.content,
                            result.tool_executions,
                            requested_products,
                        )
                        if query.casefold() in requested_product_keys
                    ]
                    if missing_groups:
                        repair_messages = list(result.messages)
                        repair_messages.append({
                            "role": "system",
                            "content": (
                                "Your previous answer omitted requested product groups: "
                                + ", ".join(missing_groups)
                                + ". Revise the answer using one line per requested "
                                "group in the format '<query>: <product name> — <price>'. "
                                "For groups with no results, state that explicitly. "
                                "Give one recommendation for each requested product. "
                                "Use only products and prices from the matching "
                                "product_search group. "
                                "Do not perform another product search."
                            ),
                        })
                        repair = await oda_loop.run(
                            repair_messages,
                            allowed_tools=[],
                        )
                        repair_content = repair.content
                        remaining_missing_groups = [
                            query
                            for query in _missing_product_groups(
                                repair_content,
                                result.tool_executions,
                                requested_products,
                            )
                            if query.casefold() in requested_product_keys
                        ]
                        if remaining_missing_groups:
                            repair_content = _format_verified_oda_results(
                                requested_products,
                                result.tool_executions,
                                request.items,
                            )
                        result = AgentLoopResult(
                            content=repair_content,
                            messages=repair.messages,
                            tool_executions=result.tool_executions,
                            rounds=result.rounds + repair.rounds,
                        )
                else:
                    if request.intent == "recipe_search":
                        allowed_tools = ["recipe_search"]
                    else:
                        allowed_tools = [
                            name
                            for name in oda_runtime.registry.names()
                            if name not in {"product_search", "recipe_search"}
                            and oda_runtime.registry.get(name).read_only
                        ]
                    result = await oda_loop.run(
                        messages_with_context,
                        allowed_tools=allowed_tools,
                    )
        else:
            normalized_input = user_input.casefold()
            is_cv_based_open_search = (
                agent_id == "job-agent"
                and "cv" in normalized_input
                and any(
                    phrase in normalized_input
                    for phrase in (
                        "nye stillinger",
                        "ny stilling",
                        "nye jobber",
                        "ny jobb",
                        "new positions",
                        "new jobs",
                        "find jobs",
                    )
                )
            )

            allowed_tools = None

            if is_cv_based_open_search:
                allowed_tools = [
                    "job_get_candidate_profile",
                    "web_search",
                ]
            elif (
                agent_id == "job-agent"
                and "konkrete stillingsannonsen" in user_input.lower()
            ):
                allowed_tools = [
                    "job_find_advertisement",
                    "job_verify_advertisement",
                ]

            try:
                if allowed_tools is None:
                    result = await agent_loop.run(
                        messages_with_context
                    )
                else:
                    result = await agent_loop.run(
                        messages_with_context,
                        allowed_tools=allowed_tools,
                    )
            except AgentToolError as exc:
                if (
                    is_cv_based_open_search
                    and "job_get_candidate_profile" in str(exc)
                ):
                    result = AgentLoopResult(
                        content=(
                            "Jeg kunne ikke hente kandidatprofilen fra CV-en. "
                            "Jeg har derfor ikke utført et CV-basert jobbsøk."
                        ),
                        messages=messages_with_context,
                        tool_executions=[],
                        rounds=1,
                    )
                else:
                    raise

        if agent_id == "job-agent":
            normalized_input = user_input.casefold()

            empty_lookup = next(
                (
                    execution
                    for execution in reversed(
                        result.tool_executions
                    )
                    if (
                        execution.name
                        == "job_find_existing"
                        and execution.result.get(
                            "jobs"
                        ) == []
                    )
                ),
                None,
            )

            advertisement_already_found = any(
                execution.name == "job_find_advertisement"
                for execution in result.tool_executions
            )

            should_continue_discovery = (
                empty_lookup is not None
                and not advertisement_already_found
                and "finn" in normalized_input
                and (
                    "jobbdatabasen" in normalized_input
                    or "jobbdatabase" in normalized_input
                )
            )

            if should_continue_discovery:
                position = empty_lookup.arguments.get("position")
                company = empty_lookup.arguments.get("company")
                if (
                    not isinstance(position, str)
                    or not position.strip()
                    or not isinstance(company, str)
                    or not company.strip()
                ):
                    raise AgentToolError(
                        "Advertisement discovery requires a position and company "
                        "from the database lookup."
                    )

                advertisement_arguments = {
                    "position": position,
                    "company": company,
                }
                advertisement = await agent_loop.execute_tool(
                    "job_find_advertisement",
                    advertisement_arguments,
                )
                additional_executions = [
                    AgentToolExecution(
                        name="job_find_advertisement",
                        arguments=advertisement_arguments,
                        result=advertisement,
                    )
                ]
                preferred_url = get_preferred_advertisement_url(advertisement)

                if preferred_url:
                    verification_arguments = {"url": preferred_url}
                    verification = await agent_loop.execute_tool(
                        "job_verify_advertisement",
                        verification_arguments,
                    )
                    if verification.get("verified") is True:
                        result = AgentLoopResult(
                            content=(
                                "Fant og verifiserte stillingsannonsen "
                                f"{position} hos {company}: "
                                f"{preferred_url}"
                            ),
                            messages=result.messages,
                            tool_executions=result.tool_executions,
                            rounds=result.rounds,
                        )
                    additional_executions.append(
                        AgentToolExecution(
                            name="job_verify_advertisement",
                            arguments=verification_arguments,
                            result=verification,
                        )
                    )

                result = AgentLoopResult(
                    content=result.content,
                    messages=result.messages,
                    tool_executions=(
                        result.tool_executions + additional_executions
                    ),
                    rounds=result.rounds,
                )

        assistant_message = (
            result.content
            if agent_id == "oda" and bare_product_list
            else self._apply_temporal_consistency(result.content)
        )

        if (
            agent_id == "oda"
            and request.intent == "product_search"
            and not _is_verified_oda_response(
                assistant_message,
                requested_products,
                result.tool_executions,
                request.items,
            )
        ):
            assistant_message = _format_verified_oda_results(
                requested_products,
                result.tool_executions,
                request.items,
            )

        self._save_assistant_message(
            assistant_message
        )

        return AgentLoopResult(
            content=assistant_message,
            messages=result.messages,
            tool_executions=result.tool_executions,
            rounds=result.rounds,
        )

    def chat_stream(
        self,
        user_input: str,
    ) -> Iterator[str]:
        messages_with_context = (
            self._begin_chat_turn(user_input)
        )
        response_stream = ollama.chat(
            model=MODEL,
            messages=messages_with_context,
            stream=True,
        )

        response_parts = []
        is_current_web_response = getattr(
            self,
            "last_web_current_information",
            False,
        )

        for response_chunk in response_stream:
            content = response_chunk.message.content

            if not content:
                continue

            response_parts.append(content)

            if not is_current_web_response:
                yield content

        assistant_message = "".join(
            response_parts
        )

        if is_current_web_response:
            assistant_message = (
                self._apply_temporal_consistency(
                    assistant_message
                )
            )

            if assistant_message:
                yield assistant_message

        self._save_assistant_message(
            assistant_message
        )

    # ---------------------------------------------------------
    # Conversation management
    # ---------------------------------------------------------

    def clear_history(self):
        self.conversation_id = None
        self.messages = self._new_message_list()
        self.last_document_sources = []
        self.last_web_sources = []
        self.last_web_current_information = False
        self.last_web_context = ""

    def list_conversations(self):
        return self.memory.list_conversations()

    def load_conversation(
        self,
        conversation_id: str,
    ) -> bool:
        if not self.memory.conversation_exists(
            conversation_id
        ):
            return False

        stored_messages = (
            self.memory.load_messages(
                conversation_id
            )
        )

        self.conversation_id = (
            conversation_id
        )

        self.messages = (
            self._new_message_list()
        )

        self.messages.extend(
            stored_messages
        )

        self.last_document_sources = []
        self.last_web_sources = []
        self.last_web_current_information = False
        self.last_web_context = ""

        return True

    def cleanup_empty_conversations(self) -> int:
        return (
            self.memory.cleanup_empty_conversations()
        )

    # ---------------------------------------------------------
    # Long-term memory management
    # ---------------------------------------------------------

    def remember(
        self,
        content: str,
        category: str = "general",
    ) -> bool:
        embedding = (
            self.embedding_service.create_embedding(
                content
            )
        )

        return self.memory.save_memory(
            category=category,
            content=content,
            embedding=embedding,
            embedding_model=EMBEDDING_MODEL,
        )

    def list_memories(self):
        return self.memory.list_memories()

    def forget(
        self,
        memory_id: int,
    ) -> bool:
        return self.memory.delete_memory(
            memory_id
        )

    def reindex_memories(self) -> int:
        memories = (
            self.memory.get_memories_without_embeddings()
        )

        indexed_count = 0

        for memory_id, content in memories:
            embedding = (
                self.embedding_service.create_embedding(
                    content
                )
            )

            self.memory.update_memory_embedding(
                memory_id=memory_id,
                embedding=embedding,
                embedding_model=EMBEDDING_MODEL,
            )

            indexed_count += 1

        return indexed_count

    def search_memories(
        self,
        query: str,
    ):
        query_embedding = (
            self.embedding_service.create_embedding(
                query
            )
        )

        return self.memory.search_memories(
            query=query,
            query_embedding=query_embedding,
            embedding_model=EMBEDDING_MODEL,
            top_k=MEMORY_TOP_K,
            min_similarity=MEMORY_MIN_SIMILARITY,
            semantic_weight=SEMANTIC_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
        )

    # ---------------------------------------------------------
    # Document management
    # ---------------------------------------------------------

    def index_documents(self):
        return (
            self.document_rag.index_all_documents()
        )

    def index_document(
        self,
        file_path,
    ) -> int:
        return self.document_rag.index_document(
            file_path
        )

    def list_documents(self):
        return (
            self.document_rag.list_documents()
        )

    def get_document(self, document_id: int):
        return self.document_rag.get_document(
            document_id
        )

    def search_documents(
        self,
        query: str,
    ):
        return self.document_rag.search(
            query
        )

    def delete_document(
        self,
        document_id: int,
    ) -> bool:
        return self.document_rag.delete_document(
            document_id
        )