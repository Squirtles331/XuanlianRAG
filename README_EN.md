# <img src="docs/brand/xuanlink.svg" width="420" alt="XuanLink">

[简体中文](README.md) | **English**

**XuanLink** brings **enterprise knowledge bases, AI agents, and visual workflows** together in one platform. It helps teams organize information scattered across the company and turn their expertise into assistants and workflows others can reuse.

Bring policies, product manuals, project documents, and business reports into a knowledge base where employees can ask questions. Customer support, sales, and operations teams can then build agents tailored to their roles. For tasks like writing proposals or running project retrospectives, a visual workflow connects document retrieval, data analysis, drafting, and human review.

- **Trace answers to their sources.** With retrieval-augmented generation (RAG), employees can ask questions in everyday language and find answers in documents and spreadsheets they have permission to read. Select a citation to check a policy clause or a spreadsheet cell in the exact version the answer refers to.

- **Give each team its own assistant.** A support agent can look up instructions in a product manual while a presales agent uses the same manual to draft a proposal that addresses a customer's requirements. Each agent has its own prompts, model, retrieval strategy, skills, and tools. Agents can also work together on a shared task.

- **Build repeatable workflows on a visual canvas.** Choose from 20 node types, including knowledge retrieval, agent calls, conditional branches, parallel tasks, and human confirmation. A proposal workflow can check for missing information, ask the person responsible to fill any gaps, then draft the proposal and send it for review.

- **Control access and preserve version history.** Set access by project and role. Agents stay within the user's permissions, and sending content to an external model requires separate authorization. When a document changes, existing citations keep their original version references.

## UI preview

[![An answer with the cited passage open in the source panel](docs/previews/knowledge-qa.png)](docs/previews/knowledge-qa.png)

[![Document chunks with table headers, rows, and a missing value](docs/previews/document-chunks.png)](docs/previews/document-chunks.png)

[![Side-by-side comparison of figures from two documents](docs/previews/fact-review.png)](docs/previews/fact-review.png)

[![Visual workflow editor with parallel tasks and a conditional branch](docs/previews/workflow.png)](docs/previews/workflow.png)

[![Changes between two versions of a report](docs/previews/revision-diff.png)](docs/previews/revision-diff.png)

## Feature overview

<table>
  <thead>
    <tr><th width="130">Area</th><th>Platform design</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>Knowledge bases</strong></td><td>Organize documents in company, project, and personal spaces. Set who can read each document and keep citations tied to the version originally used.</td></tr>
    <tr><td><strong>Q&amp;A</strong></td><td>Choose a knowledge base, ask follow-up questions, and revisit past conversations. Open a citation to check the source text, document version, and passage location.</td></tr>
    <tr><td><strong>Agents</strong></td><td>Configure models, prompts, knowledge bases, and retrieval strategies for each role. Evaluate, release, and roll back each agent independently.</td></tr>
    <tr><td><strong>Agent teams</strong></td><td>A lead agent divides the work among specialists and combines their results. If key findings conflict, reviewers can inspect the evidence for each one.</td></tr>
    <tr><td><strong>Visual workflows</strong></td><td>Combine 20 node types to build branches, run tasks in parallel, and request human confirmation. Save common sequences as reusable subworkflows.</td></tr>
    <tr><td><strong>Skills and tools</strong></td><td>Turn business methods into reusable skills. Before an agent calls a registered tool, the platform checks its arguments, permissions, and budget.</td></tr>
    <tr><td><strong>Memory</strong></td><td>Keep memories separate by user, project, and agent. Users can inspect, correct, or revoke confirmed long-term memories.</td></tr>
    <tr><td><strong>Data analysis</strong></td><td>Compare fields across documents and check units, reporting periods, and definitions. Flag missing or conflicting values for the person responsible to resolve.</td></tr>
    <tr><td><strong>Drafting and review</strong></td><td>Draft from templates, compare edits by paragraph, and lock text. Publication requires checks on versions, citations, and an independent reviewer's sign-off.</td></tr>
    <tr><td><strong>Access and audit</strong></td><td>Check permissions for retrieval, sharing, and delegation. Verify separate authorization before sending data to an external model and record the decision for audit.</td></tr>
    <tr><td><strong>Evaluation and monitoring</strong></td><td>Compare retrieval quality, citation accuracy, response times, and model usage. Use task records and traces to investigate problems.</td></tr>
  </tbody>
</table>

### Components and formats

<table>
  <thead>
    <tr><th width="130">Component</th><th>Technologies and formats</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>Document parsing</strong></td><td>PDFs with a text layer, Word (DOCX), Excel (XLSX), CSV, plain text (TXT), and Markdown</td></tr>
    <tr><td><strong>Model services</strong></td><td>Large language models, embeddings, and reranking through a single gateway to approved external services</td></tr>
    <tr><td><strong>Retrieval</strong></td><td>Exact matching and full-text search in PostgreSQL, vector search in Qdrant, hybrid retrieval, and reranking</td></tr>
    <tr><td><strong>Workflow nodes</strong></td><td>Knowledge retrieval, agent calls, multi-agent collaboration, conditional branches, parallel execution, merges, human confirmation, review, and subworkflows</td></tr>
    <tr><td><strong>Document export</strong></td><td>Markdown (MD) and Word (DOCX), with distinct draft and final versions</td></tr>
  </tbody>
</table>

## Architecture

[![XuanLink architecture with a Java gateway, Python services, a model gateway, and separate stores for records, cache entries, vectors, and files](docs/diagrams/platform-overview-en.svg)](docs/diagrams/platform-overview-en.svg)

In the target architecture, the web app reaches Python services through a Java API layer. Agents and workflows share a retrieval service. The task engine handles delegation, workflow execution, and recovery after interruptions. The model gateway checks authorization to send data externally and verifies the available budget before each call.

<details>
<summary><strong>Knowledge base Q&amp;A</strong> · From document ingestion to citation checks</summary>

**Local Q&A** currently searches authorized passages by Chinese keywords and identifiers without calling a model. For example, a search for `HR-001 年假` treats `HR-001` as one term and `年假` (annual leave) as another. The search ranks passages by the number of matching terms and includes the document version and line numbers with each result.

**Retrieval-augmented generation (RAG)** is designed to cite only passages retrieved for the current question that the user is authorized to read.

1. **Parse and chunk documents.** Split documents by section, paragraph, and table. Record each chunk's version and source location. When splitting long tables, retain headers, units, and row and column positions.
2. **Combine search methods.** Restrict the search to authorized documents, then run exact identifier matching, full-text search, and vector search in parallel. Merge and rank results before restoring table headers, units, and section context from the same document version.
3. **Generate and verify answers.** The model cites retrieved passages in its answer. The platform checks each figure and unit. If records disagree, it shows the sources side by side for the person responsible to review.

![Document parsing, chunking, indexing, permission checks, context assembly, and citation verification](docs/diagrams/rag-en.svg)

</details>

<details>
<summary><strong>Multi-agent collaboration</strong> · Delegating tasks and combining results</summary>

The lead agent assigns work only to approved specialists. Each subtask stays within the parent task's permissions, budget, and deadline. The task engine tracks execution across agents. When key facts conflict, it preserves the evidence on both sides for human review.

![The lead agent delegates work and collects evidence from Q&amp;A, fact-checking, and drafting agents](docs/diagrams/agents-en.svg)

</details>

## Features in action

These three fictional scenarios illustrate the platform design.

### Knowledge base Q&A with citations

**Open a citation to check the original wording.** A new colleague asks who approves requests to join a project. The assistant finds the relevant clause in the *Project Collaboration Guide* and cites the version and section. Selecting the citation highlights the passage in the side panel.

[![Section 4 of the collaboration guide says the project lead approves requests to join the project](docs/diagrams/feature-knowledge-qa-en.svg)](docs/diagrams/feature-knowledge-qa-en.svg)

### Multi-agent collaboration

**Check requirements and delivery scope in parallel.** During a project handoff, one agent reads the customer's requirements and another checks the project scope. Both documents list customer data and orders for migration, but only the requirements mention past attachments. The draft delivery checklist cites both documents and flags the attachments for the project lead to confirm.

[![Two agents compare project documents and flag past attachments for the project lead to confirm](docs/diagrams/feature-agent-team-en.svg)](docs/diagrams/feature-agent-team-en.svg)

### Visual workflows

**Reuse the same process for every project retrospective.** Connect retrieval, conditional logic, agent, and human review nodes on the canvas. If all weekly reports and meeting minutes are available, the writing agent drafts a report from a template. If anything is missing, the workflow waits for a team member to supply and confirm it before drafting resumes.

[![A retrospective workflow checks the source documents, requests missing material, and routes the draft for human review](docs/diagrams/feature-workflow-en.svg)](docs/diagrams/feature-workflow-en.svg)

## Tech stack

<table>
  <thead>
    <tr><th width="72">Layer</th><th>Stack</th><th>Purpose</th></tr>
  </thead>
  <tbody>
    <tr><td><strong><a href="web/frontend/README.md">Frontend</a></strong></td><td>Vue 3, Type<wbr>Script, Vite, Pinia</td><td>Q&amp;A, agent setup, and workflow editing</td></tr>
    <tr><td><strong><a href="web/admin/README.md">Admin</a></strong></td><td>Vue 3, Type<wbr>Script, Arco Design Vue</td><td>Access control, tenant plans, system settings, and analytics</td></tr>
    <tr><td><strong>API layer</strong></td><td>Java 17, Spring Boot, Conti<wbr>New Starter</td><td>Identity checks, access control, and request routing</td></tr>
    <tr><td><strong>Core APIs</strong></td><td>Python 3.14, FastAPI, Pydantic</td><td>Search content, run agents, and manage tasks</td></tr>
    <tr><td><strong>Data access</strong></td><td>SQL<wbr>Alchemy, Psycopg, Alembic</td><td>Run queries and manage schema changes</td></tr>
    <tr><td><strong>Data store</strong></td><td>Postgre<wbr>SQL</td><td>Access rules, version history, task state, and full-text search</td></tr>
    <tr><td><strong>Vector search</strong></td><td>Qdrant</td><td>Index vectors for semantic search</td></tr>
    <tr><td><strong>Jobs</strong></td><td>Celery, Redis</td><td>Queue and run jobs</td></tr>
    <tr><td><strong>Files</strong></td><td>S3 API, Boto3</td><td>Store source files and exports</td></tr>
  </tbody>
</table>
