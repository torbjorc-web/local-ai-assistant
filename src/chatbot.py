import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import ollama

from src.job_agent import (
    get_job_database_path,
    get_preferred_advertisement_url,
)
from src.agent_loop import (
    AgentLoop,
    AgentLoopResult,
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


_ODA_EXPLICIT_PRODUCT_LIST = re.compile(
    r"\bjeg\s+trenger\s+([\w-]+(?:\s*,\s*[\w-]+)+"
    r"\s+og\s+[\w-]+)(?=\s*(?:[.!?]|$))",
    re.IGNORECASE,
)
_ODA_SINGLE_PRODUCT = re.compile(
    r"\s*finn\s+([^\W\d_]+(?:-[^\W\d_]+)?)\s+"
    r"(?:hos|på)\s+oda\s*[.!?]?\s*",
    re.IGNORECASE,
)


def _missing_product_groups(
    content: str,
    executions: list[AgentToolExecution],
) -> list[str]:
    names_by_query: dict[str, list[str]] = {}
    original_queries: dict[str, str] = {}
    for execution in executions:
        if execution.name != "product_search":
            continue
        groups = execution.result.get("result")
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            query = group.get("query")
            products = group.get("products")
            if not isinstance(query, str) or not query.strip() or not isinstance(products, list):
                continue
            key = query.casefold()
            original_queries.setdefault(key, query)
            names = names_by_query.setdefault(key, [])
            for product in products:
                if isinstance(product, dict):
                    name = product.get("name")
                    if isinstance(name, str) and name.strip():
                        names.append(name.casefold())

    normalized_content = content.casefold()
    return [
        original_queries[query]
        for query, names in names_by_query.items()
        if names and not any(name in normalized_content for name in names)
    ]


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
        "result. "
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


class Chatbot:
    def __init__(
        self,
        project_root: Path | None = None,
        job_agent_runtime=None,
    ):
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
        self.oda_loop_factory = lambda registry: AgentLoop(
            model=AGENT_MODEL,
            registry=registry,
            chat_model=ollama,
        )
        self.job_agent_loop = None

        try:
            job_database_path = get_job_database_path()
        except ValueError:
            pass
        else:
            self.job_agent_loop = AgentLoop(
                model=AGENT_MODEL,
                registry=create_job_agent_tool_registry(
                    db_path=job_database_path,
                ),
                chat_model=ollama,
                allow_controlled_execution=True,
            )
        self.project_agent_loops = {}

        for agent_id in (
            "timeplan",
            "lokal-booking-drammen",
        ):
            project_agent_root = (
                get_project_agent_root(agent_id)
            )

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
            single_product = _ODA_SINGLE_PRODUCT.fullmatch(user_input)
            if single_product:
                oda_runtime = self.oda_runtime_factory(
                    requested_products=[single_product.group(1)]
                )
            else:
                oda_runtime = self.oda_runtime_factory()
            async with oda_runtime:
                oda_loop = self.oda_loop_factory(oda_runtime.registry)
                product_list = _ODA_EXPLICIT_PRODUCT_LIST.search(user_input)
                if product_list:
                    allowed_tools = [
                        name
                        for name in oda_runtime.registry.names()
                        if name not in {
                            "likely_to_buy",
                            "similar_and_related_products",
                        }
                    ]
                    result = await oda_loop.run(
                        messages_with_context,
                        allowed_tools=allowed_tools,
                    )
                    requested_products = re.split(
                        r"\s*,\s*|\s+og\s+",
                        product_list.group(1),
                        flags=re.IGNORECASE,
                    )
                    searched_products = {
                        query.casefold()
                        for execution in result.tool_executions
                        if execution.name == "product_search"
                        for query in execution.arguments.get("queries", [])
                        if isinstance(query, str)
                    }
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
                            search_result = await oda_runtime.registry.execute(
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

                    requested_queries = {
                        product.casefold() for product in requested_products
                    }
                    missing_groups = [
                        query
                        for query in _missing_product_groups(
                            result.content,
                            result.tool_executions,
                        )
                        if query.casefold() in requested_queries
                    ]
                    if missing_groups:
                        repair_messages = list(result.messages)
                        repair_messages.append({
                            "role": "system",
                            "content": (
                                "Your previous answer omitted requested product groups: "
                                + ", ".join(missing_groups)
                                + ". Revise the answer so every requested product group "
                                "with available search results is represented. "
                                "Give one recommendation for each requested product. "
                                "Use only the existing product_search results. "
                                "Do not perform another product search."
                            ),
                        })
                        repair = await oda_loop.run(
                            repair_messages,
                            allowed_tools=[],
                        )
                        result = AgentLoopResult(
                            content=repair.content,
                            messages=repair.messages,
                            tool_executions=result.tool_executions,
                            rounds=result.rounds + repair.rounds,
                        )
                else:
                    result = await oda_loop.run(messages_with_context)
        else:
            agent_loop = self.agent_loop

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

            if agent_id == "job-agent":
                job_agent_loop = getattr(
                    self,
                    "job_agent_loop",
                    None,
                )

                if job_agent_loop is not None:
                    agent_loop = job_agent_loop

            elif agent_id is not None:
                agent_loop = getattr(
                    self,
                    "project_agent_loops",
                    {},
                ).get(
                    agent_id,
                    self.agent_loop,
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
            self._apply_temporal_consistency(
                result.content
            )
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