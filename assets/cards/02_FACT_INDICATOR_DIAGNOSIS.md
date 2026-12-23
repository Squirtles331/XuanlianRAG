# 事实、指标、诊断方法资产卡（虚构，未发布）
- I01 TERM-OEE：设备综合效率，单位比例；来源“演示术语”，industry制造；实际术语标准待确认。
- I02 FACT-RUN-TIME：subject=device, attribute=run_time, scope=production line, period=day, type=decimal, unit=minute, required_evidence=生产记录，nature=observed；missing=unknown，critical=true，actual owner=待定。
- I03 FORMULA-OEE-DEMO：revision draft1，A=运行/计划，P=理想节拍×总量/运行，Q=良品/总量，OEE=A×P×Q。输入示例（虚构）计划480min、运行420min、理想周期1min/件、总产量400、良品390；A=0.875，P=400/420，Q=0.975，OEE=390/480=0.8125。缺项/零分母、不同scope/量纲不计算，异常>1提示；实际企业定义未批准，严禁用于正式评分。
- I04 RULE-UNKNOWN：当证据缺失，返回unknown候选，禁止填0。
- I07 DEMO-DIAG：维度设备/生产/质量/数据，题项“是否提供可核验的生产过程记录、系统数据及责任人”；证据状态 complete/partial/missing；不得自动评级；实际方法、评分权重、等级、标准文件及审批人待提供。
实际卡需要：asset_id/revision/status/scope/source/effective_date/owner/reviewer/dependencies/applicable industry/approval, criteria/units/calculation/evidence policy。
