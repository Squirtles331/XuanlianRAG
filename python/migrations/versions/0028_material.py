"""按项目和材料版本固定来源与章节。

正文放在受控对象库，PG 只保存不可变引用和事务指针。
"""

from alembic import op

revision = "0028"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """先锁住材料主记录，再写入当前材料对应的章节修订。

    历史版本不能被同一命令重写，命令重放只能返回原版本。
    """
    op.execute("""
        CREATE TABLE material (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            revision bigint NOT NULL CHECK(revision>0), trace_id uuid NOT NULL,
            UNIQUE(tenant_id,project_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE material_revision (
            material_id uuid REFERENCES material(id), revision bigint NOT NULL,
            base_revision bigint NOT NULL, actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            template_revision uuid NOT NULL, fact_snapshot uuid NOT NULL,
            outline_hash varchar(64) NOT NULL, content_ref uuid NOT NULL,
            content_hash varchar(64) NOT NULL, command_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(material_id,revision), UNIQUE(material_id,command_id),
            CHECK(base_revision>=0 AND revision=base_revision+1)
        )
    """)
    op.execute("""
        CREATE TABLE chapter_revision (
            material_id uuid NOT NULL, chapter_key varchar(64) NOT NULL,
            revision bigint NOT NULL CHECK(revision>0), editor uuid NOT NULL,
            material_version bigint NOT NULL, locked boolean NOT NULL,
            content_hash varchar(64) NOT NULL, run_id uuid, trace_id uuid NOT NULL,
            PRIMARY KEY(material_id,chapter_key,revision),
            FOREIGN KEY(material_id,material_version)
                REFERENCES material_revision(material_id,revision)
        )
    """)


def downgrade() -> None:
    """仅在授权的可清空环境按外键顺序回退。

    不删除外部存储字节，原件受独立保留规则约束。
    """
    op.drop_table("chapter_revision")
    op.drop_table("material_revision")
    op.drop_table("material")
