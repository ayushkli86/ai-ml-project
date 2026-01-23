# DocuMind

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

DocuMind is a document storage and question-answering service. It accepts PDF files, extracts their text, indexes the content, and answers questions using relevant passages from the uploaded documents.

## How it works

```text
PDF
 └─► Text extraction / OCR
      └─► Page-aware chunks
           └─► Embeddings ──► ChromaDB

Question
 └─► Vector search + BM25
      └─► Reciprocal Rank Fusion
           └─► Optional cross-encoder
                └─► Answer with source pages
```

## Features

