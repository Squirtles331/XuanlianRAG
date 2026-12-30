package com.industrialai.kb.knowledge.validation;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;

/** 业务组件与应用装配共享同一个开发门禁，未启用时根本不注册路由。 */
@Target(ElementType.TYPE)
@Retention(RetentionPolicy.RUNTIME)
@Profile(KbDevelopment.DEV_PROFILE)
@ConditionalOnProperty(name = KbDevelopment.DEV_ENABLED, havingValue = "true")
public @interface KbDevelopment {
    String DEV_PROFILE = "dev & !prod & !production";
    String DEV_ENABLED = "KB_DEV_ENABLED";
}
