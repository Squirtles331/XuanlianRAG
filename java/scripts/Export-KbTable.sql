-- 在获准的 PostgreSQL 开发库中将下面的模式名、表名替换为目标表。
-- 本查询只读取结构元数据。将结果单元格复制到代码生成页面的「表结构 JSON」再点「同步结构」。
-- 只支持单列自增 BIGINT 主键 id。无符合条件的表时返回零行。未知类型使用 UNSUPPORTED，
-- 不会自动改写为其他类型。varchar 长度和 numeric 精度须按生成模板核对。
WITH target(schema_name, table_name) AS (
    VALUES ('public', 'asset_device')
), primary_key AS (
    SELECT k.table_schema, k.table_name
    FROM information_schema.table_constraints t
    JOIN information_schema.key_column_usage k
      USING (constraint_catalog, constraint_schema, constraint_name, table_catalog, table_schema, table_name)
    JOIN target p ON p.schema_name = k.table_schema AND p.table_name = k.table_name
    WHERE t.constraint_type = 'PRIMARY KEY'
    GROUP BY k.table_schema, k.table_name
    HAVING count(*) = 1 AND bool_and(k.column_name = 'id')
), fields AS (
    SELECT c.table_name, c.column_name, c.ordinal_position, c.is_nullable = 'YES' AS nullable,
           c.column_name = 'id' AND c.data_type = 'bigint'
             AND (c.is_identity = 'YES' OR c.column_default LIKE 'nextval(%') AS generated_id,
           CASE WHEN c.is_generated <> 'NEVER' OR c.column_name <> 'id' AND c.is_identity = 'YES'
                  THEN 'UNSUPPORTED'
                WHEN c.data_type = 'bigint' THEN 'BIGINT'
                WHEN c.data_type = 'integer' THEN 'INTEGER'
                WHEN c.data_type = 'character varying' THEN 'VARCHAR'
                WHEN c.data_type = 'text' THEN 'TEXT'
                WHEN c.data_type = 'boolean' THEN 'BOOLEAN'
                WHEN c.data_type = 'numeric' THEN 'DECIMAL'
                WHEN c.data_type = 'timestamp without time zone' THEN 'TIMESTAMP'
                ELSE 'UNSUPPORTED' END AS field_type
    FROM information_schema.columns c
    JOIN primary_key k USING (table_schema, table_name)
)
SELECT json_build_object(
    'table', table_name,
    'columns', json_agg(
        json_build_object('name', column_name, 'type', field_type, 'nullable', nullable)
        ORDER BY (column_name = 'id') DESC, ordinal_position
    )
) AS table_structure
FROM fields
GROUP BY table_name
HAVING bool_or(generated_id) AND count(*) BETWEEN 2 AND 32;
