package com.industrialai.kb.knowledge.service.impl;

import java.util.List;
import java.util.UUID;

import com.industrialai.kb.common.exception.AccessFailure;
import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.client.PythonClient;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.service.KbService;

/** 每次请求重新验证浏览器身份。只有可信委派可以进入 Python 客户端。 */
public final class DefaultKbService implements KbService {

    private final DevAccess access;
    private final PythonClient client;

    public DefaultKbService(DevAccess access, PythonClient client) {
        this.access = access;
        this.client = client;
    }

    @Override
    public Object execute(KbOperation operation, KbRequest request, List<String> authorization, UUID trace) {
        try {
            DevAccess.Identity identity = access.authenticate(authorization);
            return client.execute(operation, request, identity, trace);
        } catch (AccessFailure failure) {
            // 登记不可读或委派失效属于服务不可用，不能误触发浏览器退出。
            throw new KbFailure(switch (failure.reason()) {
                case UNAUTHENTICATED -> KbFailure.Code.UNAUTHENTICATED;
                case UNAVAILABLE -> KbFailure.Code.UPSTREAM_UNAVAILABLE;
            });
        }
    }
}
