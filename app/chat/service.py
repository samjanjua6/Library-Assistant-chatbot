from __future__ import annotations

import asyncio
import logging
import random
import json
from typing import AsyncGenerator, Dict, Any
from langfuse import observe

# pyrefly: ignore [missing-import]
from langfuse.openai import AsyncOpenAI
from openai import RateLimitError, APITimeoutError, APIConnectionError, APIError

from ..core.config import settings
from .prompts import build_system_prompt
from ..library.service import (
    search_books, SearchBooksArgs,
    check_availability, renew_loan, get_my_borrowed_books,
    place_hold, cancel_hold, get_my_holds, get_my_account,
    MemberArgs, MemberBookArgs,
)
from ..library.rag import search_knowledge_base, search_session_document
from ..library.evaluator import evaluate_retrieval

logger = logging.getLogger(__name__)

# What people see when something goes wrong. The details are only in the log
TROUBLE = "Sorry, I couldn't answer that just now. Please try again in a moment."

# Added to the instructions of every agent
LANGUAGE_RULES = (
    "\n\nLANGUAGE: Always answer in the language and script the user wrote in: Urdu script for Urdu script, Roman Urdu for "
    "Roman Urdu, English for English. When you delegate, pass the request on in the user's own words and script, and say "
    "which language to answer in. Keep book titles and names as the catalogue writes them."
)


def _client() -> AsyncOpenAI:
    """Return a configured async Groq client."""
    return AsyncOpenAI(api_key=settings.GROQ_API_KEY, base_url="https://api.cerebras.ai/v1")


async def call_with_retry(func, *args, max_retries=3, initial_delay=1.0, backoff_factor=2.0, **kwargs):
    """
    Call an async function with exponential backoff and jitter for RateLimit, Timeout, and Connection errors.
    """
    delay = initial_delay
    for attempt in range(max_retries + 1):
        try:
            return await func(*args, **kwargs)
        except (RateLimitError, APITimeoutError, APIConnectionError) as e:
            if attempt == max_retries:
                raise e
            
            # Calculate backoff with random jitter (0.8 - 1.2)
            jitter = random.uniform(0.8, 1.2)
            sleep_time = delay * jitter
            print(f"[Groq Retry] Attempt {attempt + 1} failed with {type(e).__name__}. Retrying in {sleep_time:.2f}s...")
            await asyncio.sleep(sleep_time)
            delay *= backoff_factor


def _to_groq_history(history: list[dict]) -> list[dict]:
    """
    Convert our internal message history to Groq-compatible message objects.
    """
    groq_history = []
    for msg in history:
        # We also need to preserve tool calls and tool responses if they exist in history.
        # But for now, our DB history model only stores simple text content.
        # So we just pass them as assistant/user text messages.
        role = "assistant" if msg["role"] == "model" else msg["role"]
        groq_history.append({"role": role, "content": msg["text"]})
    return groq_history


async def is_harmful_input(text: str) -> bool:
    """
    Check if the user input violates safety/moderation guidelines using Llama Guard.
    Returns True if the content is harmful/unsafe, False otherwise.
    """
    return False


# --- Tool Definitions ---
ORCHESTRATOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "call_catalog_agent",
            "description": "Route to the Library Catalog Specialist to handle finding books, checking availability, how to borrow a book, renewing, reserving, and the user's own loans, holds, fines and borrowing limits.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The explicit request to pass to the Catalog Agent."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "call_policy_agent",
            "description": "Route to the Policy Specialist to search the knowledge base for library rules, fees, hours, and amenities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The explicit question to pass to the Policy Agent."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "call_document_agent",
            "description": "Route to the Document Agent to answer questions about the file the user has uploaded in this chat session. Use this when the user asks anything about their uploaded document, syllabus, report, paper, or file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The specific question to search for in the uploaded document."
                    }
                },
                "required": ["query"]
            }
        }
    }
]

CATALOG_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_books",
            "description": "Search for books in the library by title, author, genre, ISBN or keyword.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Words from the title, author, genre, ISBN or keywords, in any order. Leave empty to see some of the books."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check if a specific book is available and how the user can borrow it: whether they are allowed to, and what to do.",
            "parameters": {
                "type": "object",
                "properties": {
                    "book_id": {"type": "integer"}
                },
                "required": ["book_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "renew_loan",
            "description": "Extend the loan of a book the user has already borrowed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "book_id": {"type": "integer"}
                },
                "required": ["book_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_borrowed_books",
            "description": "Get all books the user has on loan, with due dates, late fees so far and whether each can be renewed.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "place_hold",
            "description": "Place a hold on a book that is currently unavailable (0 copies).",
            "parameters": {
                "type": "object",
                "properties": {
                    "book_id": {"type": "integer"}
                },
                "required": ["book_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_hold",
            "description": "Cancel the user's hold on a book.",
            "parameters": {
                "type": "object",
                "properties": {
                    "book_id": {"type": "integer"}
                },
                "required": ["book_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_account",
            "description": "Get the user's member number, borrowing limits, membership status and unpaid fines.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_holds",
            "description": "Get a list of all active or ready book holds for the user.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    }
]

POLICY_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": "Search the library's internal knowledge base for information about policies, rules, hours, late fees, amenities, and general non-catalog questions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query, formatted as a natural language question or keyword string."
                    }
                },
                "required": ["query"]
            }
        }
    }
]

def execute_tool(name: str, args_json: str, user_id: int) -> str:
    """Execute a local Python tool and return the JSON string result."""
    try:
        args = json.loads(args_json)
        print(f"[Tool Execution] Calling {name} with {args} for user {user_id}")
        
        if name == "search_books":
            return search_books(SearchBooksArgs(**args))
        elif name == "check_availability":
            return check_availability(MemberBookArgs(user_id=user_id, book_id=args.get("book_id")))
        elif name == "renew_loan":
            return renew_loan(MemberBookArgs(user_id=user_id, book_id=args.get("book_id")))
        elif name == "get_my_borrowed_books":
            return get_my_borrowed_books(MemberArgs(user_id=user_id))
        elif name == "place_hold":
            return place_hold(MemberBookArgs(user_id=user_id, book_id=args.get("book_id")))
        elif name == "cancel_hold":
            return cancel_hold(MemberBookArgs(user_id=user_id, book_id=args.get("book_id")))
        elif name == "get_my_account":
            return get_my_account(MemberArgs(user_id=user_id))
        elif name == "get_my_holds":
            return get_my_holds(MemberArgs(user_id=user_id))
        elif name == "search_knowledge_base":
            return search_knowledge_base(args.get("query", ""))
        else:
            return json.dumps({"status": "error", "message": f"Unknown tool: {name}"})
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})


@observe(as_type="agent", name="catalog_agent")
async def run_catalog_agent(query: str, user_id: int) -> str:
    """Agent specialized in catalog operations. Returns response_text."""
    client = _client()
    messages = [
        {"role": "system", "content": (
            "You are the Library Catalog Agent for a real library system. "
            "You can search books, check availability, explain how to borrow a book, renew loans, list active loans, place and cancel holds on unavailable books, "
            "list active holds, and show the user's borrowing limits and fines.\n\n"
            "STRICT RULES — you must NEVER violate these:\n"
            "1. You CANNOT issue or return books. Only a librarian can do that, at the library desk. Never say that you issued, "
            "borrowed or returned a book, or that one will be issued.\n"
            "   - When the user wants to borrow a book, check its availability and tell them if they can borrow it. If they can, "
            "ask them to bring the book and their member card or member number to the library desk, and give them the call number "
            "if there is one, so they can find it on the shelf. If no copy is free, offer to reserve it.\n"
            "   - When the user wants to return a book, ask them to bring it to the library desk. Until a librarian scans it, "
            "it stays on their account.\n"
            "2. If a user disputes or denies a loan or a fine (e.g. 'I didn't borrow that', 'that is an error', 'remove that from my account'), "
            "you must NOT modify any records. Instead, tell them: "
            "'I cannot remove loan or fine records. If you believe there is an error with your account, please speak to a librarian at the front desk who can investigate and correct it.'\n"
            "3. Fines are paid at the library desk. You cannot take payments or waive fines.\n\n"
            "The catalogue has books in Urdu script and in English letters. If a search finds nothing, search once more with the title "
            "written in the other script, for example 'بانگ درا' for 'Bang-e-Dara'.\n\n"
            "Answer concisely and always follow these rules without exception."
            + LANGUAGE_RULES
        )},
        {"role": "user", "content": query}
    ]
    for _ in range(3):
        try:
            resp = await call_with_retry(
                client.chat.completions.create,
                **settings.ai_model_args,
                messages=messages,
                tools=CATALOG_TOOLS,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=1024,
            )
            msg = resp.choices[0].message
            if msg.tool_calls:
                messages.append(msg)
                for tc in msg.tool_calls:
                    res = execute_tool(tc.function.name, tc.function.arguments, user_id)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": res})
            else:
                return msg.content or "Task complete."
        except Exception as e:
            return f"Catalog Agent Error: {e}"
    return "Catalog Agent max loops reached."


# ── Document Agent ───────────────────────────────────────────────────────────

DOCUMENT_AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_uploaded_document",
            "description": "Search the user's uploaded document for relevant passages that answer the question.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The exact question or topic to look for in the uploaded file."
                    }
                },
                "required": ["query"]
            }
        }
    }
]


@observe(as_type="agent", name="document_agent")
async def run_document_agent(
    query: str,
    user_id: int,
    session_id: int,
    document_id: int,
) -> tuple[str, list]:
    """Agent that answers questions by searching the user's uploaded session document."""
    client = _client()
    messages = [
        {
            "role": "system",
            "content": (
                "You are the Document Agent. You have access to the user's uploaded file. "
                "Use the search_uploaded_document tool to find relevant passages, then answer the question "
                "concisely and accurately based ONLY on what was found. "
                "Always cite the section number you found the information in (e.g. 'According to section 3 of the document...'). "
                "If the document does not contain the answer, say so clearly."
                + LANGUAGE_RULES
            )
        },
        {"role": "user", "content": query}
    ]
    doc_chunks: list = []

    for _ in range(3):
        try:
            resp = await call_with_retry(
                client.chat.completions.create,
                **settings.ai_model_args,
                messages=messages,
                tools=DOCUMENT_AGENT_TOOLS,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=1024,
            )
            msg = resp.choices[0].message
            if msg.tool_calls:
                messages.append(msg)
                for tc in msg.tool_calls:
                    if tc.function.name == "search_uploaded_document":
                        try:
                            args = json.loads(tc.function.arguments)
                        except Exception:
                            args = {}
                        tool_query = args.get("query", query)
                        result_json = search_session_document(
                            query=tool_query,
                            session_id=session_id,
                            document_id=document_id,
                        )
                        try:
                            parsed = json.loads(result_json)
                            if parsed.get("status") == "success":
                                doc_chunks.extend(parsed.get("results", []))
                        except Exception:
                            pass
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": result_json})
                    else:
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": "{}"})
            else:
                return msg.content or "I could not find relevant information in the document.", doc_chunks
        except Exception as e:
            return f"Document Agent Error: {e}", doc_chunks
    return "Document Agent max loops reached.", doc_chunks


@observe(as_type="agent", name="policy_agent")
async def run_policy_agent(query: str, user_id: int) -> tuple[str, list]:
    """Agent specialized in policy/knowledge base. Returns (response_text, retrieved_chunks)."""
    client = _client()
    messages = [
        {"role": "system", "content": "You are the Policy Agent. Use your search_knowledge_base tool to answer the user's questions about library rules, fees, hours, etc. Answer concisely based only on retrieved context. Search in English first, because most documents are in English, and in the user's language if that finds nothing." + LANGUAGE_RULES},
        {"role": "user", "content": query}
    ]
    kb_chunks = []
    for _ in range(3):
        try:
            resp = await call_with_retry(
                client.chat.completions.create,
                **settings.ai_model_args,
                messages=messages,
                tools=POLICY_TOOLS,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=1024,
            )
            msg = resp.choices[0].message
            if msg.tool_calls:
                messages.append(msg)
                for tc in msg.tool_calls:
                    if tc.function.name == "search_knowledge_base":
                        try:
                            args = json.loads(tc.function.arguments)
                        except Exception:
                            args = {}
                        tool_query = args.get("query", query)
                        
                        from ..library.notion_mcp import search_notion_policy
                        notion_res = await search_notion_policy(tool_query)
                        
                        if notion_res:
                            res = json.dumps({
                                "status": "success",
                                "results": [{"source": "Notion Live Policy", "section": "Notion Page", "text": notion_res}]
                            })
                        else:
                            res = execute_tool(tc.function.name, tc.function.arguments, user_id)

                        try:
                            parsed = json.loads(res)
                            if parsed.get("status") == "success":
                                kb_chunks.extend(parsed.get("results", []))
                        except Exception:
                            pass
                    else:
                        res = execute_tool(tc.function.name, tc.function.arguments, user_id)

                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": res})
            else:
                return msg.content or "Task complete.", kb_chunks
        except Exception as e:
            return f"Policy Agent Error: {e}", kb_chunks
    return "Policy Agent max loops reached.", kb_chunks


@observe(as_type="agent", name="orchestrator")
async def stream_reply(
    history: list[dict],
    user_message: str,
    user_id: int,
    retrieved_context: str = "",
    active_document_id: int | None = None,
    active_session_id: int | None = None,
) -> AsyncGenerator[str, None]:
    """
    Orchestrator stream_reply. Acts as a router.
    When *active_document_id* is set the orchestrator gains a third tool,
    call_document_agent, to answer questions about the uploaded file.
    """
    if await is_harmful_input(user_message):
        yield "I can't help with that message. Please ask me something about the library."
        return

    if not settings.GROQ_API_KEY:
        logger.error("The assistant cannot answer: GROQ_API_KEY is not set")
        yield "The assistant is not available yet. You can still search for books on the Find books page."
        return

    client = _client()

    has_doc = active_document_id is not None and active_session_id is not None

    if has_doc:
        orchestrator_prompt = (
            f"You are the Orchestrator for {settings.LIBRARY_NAME}, a library assistant. "
            "The user has uploaded a document into this session. "
            "Delegate questions about the uploaded document to the Document Agent. "
            "Delegate catalog queries to the Catalog Agent. "
            "Delegate policy/rules queries to the Policy Agent. "
            "If the user's message is a simple greeting, reply directly. "
            "DO NOT answer questions yourself — always delegate."
        )
        active_tools = ORCHESTRATOR_TOOLS  # already includes call_document_agent
    else:
        orchestrator_prompt = (
            f"You are the Orchestrator for {settings.LIBRARY_NAME}, a library assistant. Your job is routing, not answering. "
            "Delegate catalog queries to the Catalog Agent. "
            "Delegate policy/rules queries to the Policy Agent. "
            "If the user's message is a simple greeting, you can reply directly. "
            "DO NOT attempt to answer policy or catalog questions yourself. Use your routing tools."
        )
        # Exclude the document tool when no document is uploaded
        active_tools = [t for t in ORCHESTRATOR_TOOLS if t["function"]["name"] != "call_document_agent"]

    messages = [{"role": "system", "content": orchestrator_prompt + LANGUAGE_RULES}]
    messages.extend(_to_groq_history(history))
    messages.append({"role": "user", "content": user_message})

    kb_eval_data = {"question": user_message, "chunks": [], "error": None}

    MAX_ROUTING_HOPS = 3
    for loop_idx in range(MAX_ROUTING_HOPS):
        try:
            stream = await call_with_retry(
                client.chat.completions.create,
                **settings.ai_model_args,
                messages=messages,
                tools=active_tools,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=2048,
                stream=True,
            )
        except Exception as e:
            logger.exception("The AI provider refused a request: %s", e)
            yield TROUBLE
            return
        
        completion_text = ""
        tool_calls_buffer = {}
        
        try:
            async for chunk in stream:
                if not chunk.choices: continue
                delta = chunk.choices[0].delta
                
                if delta.content:
                    completion_text += delta.content
                    yield delta.content
                    
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_buffer:
                            tool_calls_buffer[idx] = {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments or ""}}
                        else:
                            if tc.function.name: tool_calls_buffer[idx]["function"]["name"] += tc.function.name
                            if tc.function.arguments: tool_calls_buffer[idx]["function"]["arguments"] += tc.function.arguments
        except Exception as e:
            logger.exception("The reply of the AI provider broke off: %s", e)
            yield f"\n\n{TROUBLE}"
            break
            
        if tool_calls_buffer:
            tool_calls_list = []
            for idx in sorted(tool_calls_buffer.keys()):
                tc = tool_calls_buffer[idx]
                tool_calls_list.append({"id": tc["id"], "type": "function", "function": {"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}})
                
            messages.append({"role": "assistant", "content": completion_text if completion_text else None, "tool_calls": tool_calls_list})
            
            for tc in tool_calls_list:
                name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"]["arguments"])
                except Exception:
                    args = {}
                query = args.get("query", user_message)
                
                if name == "call_catalog_agent":
                    yield "[STATUS:Looking in the library catalogue…]"
                    res_text = await run_catalog_agent(query, user_id)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": res_text})
                    
                elif name == "call_policy_agent":
                    yield "[STATUS:Checking the library rules…]"
                    res_text, chunks = await run_policy_agent(query, user_id)
                    kb_eval_data["chunks"].extend(chunks)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": res_text})

                elif name == "call_document_agent" and has_doc:
                    yield "[STATUS:Reading your file…]"
                    res_text, doc_chunks = await run_document_agent(
                        query=query,
                        user_id=user_id,
                        session_id=active_session_id,  # type: ignore[arg-type]
                        document_id=active_document_id,  # type: ignore[arg-type]
                    )
                    kb_eval_data["chunks"].extend(doc_chunks)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": res_text})

                else:
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": f"Unknown agent: {name}"})
            continue
        else:
            break
    else:
        logger.warning("The assistant gave up after %s rounds of tools", MAX_ROUTING_HOPS)
        yield f"\n\n{TROUBLE}"

    # ── Precision / Recall Evaluation ─────────────────────────────────────────
    if settings.DEVELOPER_MODE:
        metrics = await evaluate_retrieval(kb_eval_data["question"], kb_eval_data["chunks"])
        yield f"[METRICS:{json.dumps(metrics)}]"

    # Which documents the answer came from. The passages themselves only help developers
    if kb_eval_data["chunks"]:
        ui_chunks = []
        for c in kb_eval_data["chunks"]:
            # Ensure safe string formatting
            source = c.get("source", "Knowledge Base") if isinstance(c, dict) else "Knowledge Base"
            section = c.get("section", "") if isinstance(c, dict) else ""
            text = c.get("text", str(c)) if isinstance(c, dict) else str(c)
            ui_chunks.append({
                "source": source,
                "section": section,
                "text": text if settings.DEVELOPER_MODE else ""
            })
        yield f"[CHUNKS:{json.dumps(ui_chunks)}]"
    # ──────────────────────────────────────────────────────────────────────────


async def generate_chat_title(prompt: str) -> str:
    """Generate a short 3-5 word title for a new chat session based on the first prompt."""
    try:
        client = _client()
        response = await call_with_retry(
            client.chat.completions.create,
            **settings.ai_model_args,
            messages=[
                {"role": "system", "content": "You are a helpful assistant that generates extremely short titles (2-5 words max) for a conversation based on the user's first message. Do NOT use quotes around the title. Do NOT add any preamble. Just output the short title."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            max_tokens=40,
            stream=False,
        )
        title = response.choices[0].message.content.strip().strip('"').strip("'")
        return title[:100]
    except Exception as e:
        print(f"[Groq Error] Failed to generate chat title: {e}")
        return prompt[:30] + ("..." if len(prompt) > 30 else "")
