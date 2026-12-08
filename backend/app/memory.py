import asyncio
import json
import os
from functools import lru_cache

from fastembed import TextEmbedding

from .db import execute, many


@lru_cache(maxsize=1)
def embedding_model():
    return TextEmbedding("sentence-transformers/all-MiniLM-L6-v2",
                         cache_dir=os.environ.get("BIYOO_EMBEDDING_CACHE"),
                         threads=2, local_files_only=True)


def vector_literal(text: str) -> str:
    vector = next(iter(embedding_model().embed([text])))
    return json.dumps(vector.tolist(), allow_nan=False)


async def memory_tool(connection, bot_id, execution_id, name, arguments):
    if name == "save_memory":
        embedding = await asyncio.to_thread(vector_literal, arguments["content"])
        await execute(connection, """
            INSERT INTO memories (id, bot_id, content, source_tag, embedding)
            VALUES (:id, :bot, :content, :source_tag, CAST(:embedding AS vector))
        """, id=execution_id, bot=bot_id, embedding=embedding, **arguments)
        return {"ok": True, "memory_id": str(execution_id), "source_tag": arguments["source_tag"]}

    embedding = await asyncio.to_thread(vector_literal, arguments["query"])
    matches = await many(connection, """
        SELECT content, source_tag, 1 - (embedding <=> CAST(:query AS vector)) AS similarity
        FROM memories WHERE bot_id = :bot ORDER BY embedding <=> CAST(:query AS vector), id LIMIT 5
    """, bot=bot_id, query=embedding)
    return {"ok": True, "matches": matches}
