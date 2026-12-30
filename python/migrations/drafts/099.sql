CREATE TABLE tool_definition (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    tool_key varchar(128) NOT NULL,
    owner_id uuid NOT NULL,
    latest_revision integer NOT NULL DEFAULT 0 CHECK (latest_revision >= 0),
    row_version bigint NOT NULL DEFAULT 1 CHECK (row_version > 0),
    trace_id uuid NOT NULL,
    UNIQUE (tenant_id, tool_key),
    UNIQUE (tenant_id, project_id, id)
);

CREATE TABLE tool_revision (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    tool_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    digest varchar(64) NOT NULL CHECK (length(digest)=64),
    connector_digest varchar(64) NOT NULL CHECK (length(connector_digest)=64),
    author_id uuid NOT NULL,
    trace_id uuid NOT NULL,
    manifest_id uuid,
    revoked boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, project_id, tool_id, version),
    FOREIGN KEY (tenant_id, project_id, tool_id)
        REFERENCES tool_definition (tenant_id, project_id, id),
    UNIQUE (tenant_id, manifest_id)
);

CREATE TABLE tool_command (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    operation varchar(64) NOT NULL,
    key_hash varchar(64) NOT NULL,
    request_hash varchar(64) NOT NULL,
    tool_id uuid NOT NULL,
    response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    trace_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, project_id, actor_id, operation, key_hash),
    FOREIGN KEY (tenant_id, project_id, tool_id)
        REFERENCES tool_definition (tenant_id, project_id, id)
);
