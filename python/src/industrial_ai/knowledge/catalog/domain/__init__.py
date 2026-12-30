"""M11 隔离上传、版本分页与原件对账的领域规则。

CatalogService 由调用方提供事务、身份和索引端口，导入本包不建立任何连接。
应用入口仍由 bootstrap.knowledge 装配上层 catalog.service.Catalog，
目录事实以 PostgreSQL 为准。领域事务状态仅在仓储提供的事务内使用。
"""
