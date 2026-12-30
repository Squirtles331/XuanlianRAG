package com.industrialai.kb.knowledge.model.resp;

import java.util.List;

/**
 * 已校验的授权分页结果，末页保留 null 游标。
 */
public record PageResp<T>(List<T> items, String nextCursor) {

    public PageResp {
        items = List.copyOf(items);
    }
}
