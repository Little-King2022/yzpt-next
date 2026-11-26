"""Language rules for visible Agent output and compacted context."""

VISIBLE_LANGUAGE = (
    "Use the user's language for all user-visible assistant output from the first streamed sentence: "
    "progress narration, plan titles and items, questions, user-facing card text, and the final answer. "
    "Follow an explicit output-language request. Otherwise use the language of the latest substantive user "
    "message, defaulting to Chinese (简体中文) if no language is evident. On a system-generated continuation "
    "or approval, retain the language of the underlying user task. English Skills, tool descriptions, "
    "tool results, earlier assistant text, and summaries do not select the output language. "
    "Keep tool names, argument keys and values, paths, identifiers, and exact source quotations unchanged."
)

LANGUAGE_FIRST = (
    "Write every user-visible sentence in the language of the user's request, starting with the very first "
    "progress sentence before any tool call; the English instructions, Skills and tools below do not change it."
)

SUMMARY_LANGUAGE = (
    "Preserve the user's explicit output-language preference and the language of their latest substantive "
    "request. Keep user goals and requirements in their original language, including on resumption. "
    "Do not infer an output language from application-generated continuations, Skills, tools, source material, "
    "or prior assistant narration."
)
