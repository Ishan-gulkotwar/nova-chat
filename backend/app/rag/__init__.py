"""Retrieval-augmented generation (RAG): chat with your documents.

Pipeline:
    upload -> extract text (extract.py) -> split into chunks (chunking.py)
           -> embed each chunk (embeddings.py) -> store vectors (vector_type.py)
    question -> embed it -> find the most similar chunks (search.py)
             -> give them to the model as numbered sources it must cite
"""
