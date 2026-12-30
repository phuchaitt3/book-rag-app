"""Import this before `qdrant_arm` or `screen`: two earlier experiment files subclass
`SqlChunkSearcher`, which #625 removed from the app. Nothing in this test uses those classes, and
the earlier files stay as they ran."""

from book_rag_api import retrieval

retrieval.SqlChunkSearcher = object
