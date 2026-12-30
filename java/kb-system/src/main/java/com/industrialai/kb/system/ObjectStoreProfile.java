package com.industrialai.kb.system;

import java.util.List;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;

/** 每个空间可保留一份 S3 兼容参数。保存期间不解析域名，不查找凭据或迁移文件。 */
record ObjectStoreProfile(String endpoint, String region, String bucket, String prefix,
        String accessKeyRef, String secretRef, boolean pathStyle) {

    private static final Pattern DOMAIN_PART = Pattern.compile("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?");
    private static final Pattern REFERENCE = Pattern.compile("KB_S3_[A-Z][A-Z0-9_]{0,57}");

    static void validate(List<ObjectStoreProfile> profiles) {
        if (profiles.size() > 1) {
            throw SystemFailure.invalid("每个空间只可保存一份对象存储参数");
        }
        profiles.forEach(ObjectStoreProfile::validate);
    }

    static List<ObjectStoreProfile> change(String method, String id, JsonNode input) {
        if (id == null && method.equals("DELETE") && input == null) {
            return List.of();
        }
        if (id != null || !method.equals("PUT")) {
            throw SystemFailure.missing();
        }
        var profile = SystemService.parse(input, ObjectStoreProfile.class);
        profile.validate();
        return List.of(profile);
    }

    private static boolean domain(String host) {
        for (String label : host.split("[.]", -1)) {
            if (!DOMAIN_PART.matcher(label).matches()) {
                return false;
            }
        }
        return true;
    }

    private void validate() {
        if (!endpoint.startsWith("https://") || endpoint.length() > 261
                || !domain(endpoint.substring(8)) || !endpoint.matches("https://.+[.][a-z]{2,63}")) {
            throw SystemFailure.invalid("请使用小写 HTTPS 域名，不含路径、端口、用户信息或参数");
        }
        if (region.length() > 48 || !DOMAIN_PART.matcher(region).matches()) {
            throw SystemFailure.invalid("区域只能包含小写字母、数字和短横线");
        }
        if (bucket.length() < 3 || bucket.length() > 63 || !domain(bucket)
                || bucket.matches("[0-9]+(?:[.][0-9]+){3}") || !pathStyle && bucket.contains(".")) {
            throw SystemFailure.invalid("请核对存储桶名称，名称含点号时请使用路径模式");
        }
        if (!prefix.isEmpty()) {
            if (prefix.length() > 160) {
                throw SystemFailure.invalid("目录前缀最长 160 个字符");
            }
            for (String part : prefix.split("/", -1)) {
                if (!part.matches("[A-Za-z0-9_-][A-Za-z0-9._-]{0,62}")) {
                    throw SystemFailure.invalid("请使用相对目录，路径段以字母、数字、下划线或短横线开头");
                }
            }
        }
        if (!REFERENCE.matcher(accessKeyRef).matches() || !REFERENCE.matcher(secretRef).matches()
                || accessKeyRef.equals(secretRef)) {
            throw SystemFailure.invalid("请填写两个不同的 KB_S3_ 环境变量引用名，不要填写密钥");
        }
    }

    @Override
    public String toString() {
        return "ObjectStoreProfile[redacted]";
    }
}
