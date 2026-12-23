# 工作流模板卡（语义图示，不是可发布实例）
- factory_qa：start→retrieval→agent回答（或llm）→end。证据引用必须M17核验，即使用户图移除某个节点仍需运行协议的强制检查。
- diagnosis_material：start→parser→fact_extract→human_confirm→collaboration[diagnostician,planner，规划依赖确认现状]→agent writer→review→human_confirm→artifact→end。review有阻断问题走失败结果/整改后新run，不使用无限循环；正式artifact服务二次验证签核。
- capability_test：start→condition→parallel→merge→assignment→transform→skill→tool→metric→subworkflow→end。用于测试节点语义；正式业务不强制使用所有节点。
每一模板在S10以完整typed DSL、批准release refs、scope、limits、版本、schema及测试发布；示范逻辑不当作可执行生产工作流。
