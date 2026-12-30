package com.industrialai.kb.support;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.util.EnumSet;
import java.util.List;

/** 两组本机集成测试共用的隔离目录，只允许当前用户访问。 */
public final class RegistryFixture {

    private RegistryFixture() {
    }

    public static Path privateDirectory(Path parent, String name) throws IOException {
        Path created = Files.createDirectory(parent.resolve(name));
        AclFileAttributeView view = Files.getFileAttributeView(created, AclFileAttributeView.class);
        view.setAcl(List.of(AclEntry.newBuilder().setType(ALLOW).setPrincipal(view.getOwner())
                .setPermissions(EnumSet.allOf(AclEntryPermission.class))
                .setFlags(FILE_INHERIT, DIRECTORY_INHERIT).build()));
        return created;
    }
}
