package com.industrialai.kb.knowledge.service;

import java.util.List;
import java.util.UUID;

import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.model.req.KbRequest;

/** 使用已校验的业务参数和独立浏览器凭据执行一次委派。 */
public interface KbService {

    Object execute(KbOperation operation, KbRequest request, List<String> authorization, UUID trace);
}
