package com.industrialai.kb.system;

import java.awt.Color;
import java.awt.Font;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.function.IntSupplier;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageOutputStream;

/** 登录图形校验只在本机内存生成和核验。每个编号仅能尝试一次，最多保留 128 个。 */
final class LoginChallenge {
    private static final SecureRandom RANDOM = new SecureRandom();
    private final Map<String, Challenge> items = new LinkedHashMap<>();

    private final IntSupplier digits;

    LoginChallenge() {
        this(() -> RANDOM.nextInt(10000, 100000));
    }

    LoginChallenge(IntSupplier digits) {
        this.digits = digits;
    }

    record View(boolean enabled, String id, String png) {
    }

    private record Challenge(String answer, Instant expiresAt) {
        @Override
        public String toString() {
            return "Challenge[redacted]";
        }
    }

    View create(boolean enabled, Instant now) {
        if (!enabled) {
            return new View(false, "", "");
        }
        items.values().removeIf(value -> !now.isBefore(value.expiresAt()));
        if (items.size() >= 128) {
            items.remove(items.keySet().iterator().next());
        }
        String id = UUID.randomUUID().toString();
        String answer = String.valueOf(digits.getAsInt());
        if (!answer.matches("[1-9][0-9]{4}")) {
            throw new IllegalArgumentException("校验码应为五位数字");
        }
        String png = image(answer);
        items.put(id, new Challenge(answer, now.plusSeconds(120)));
        return new View(true, id, png);
    }

    void verify(String id, String answer, Instant now) {
        var item = items.remove(id);
        if (item == null || !now.isBefore(item.expiresAt()) || !item.answer().equals(answer)) {
            throw new SystemFailure(422, "CAPTCHA_REQUIRED", "图形验证码错误或过期，请重新填写");
        }
    }

    void clear() {
        items.clear();
    }

    private static String image(String answer) {
        var image = new BufferedImage(144, 48, BufferedImage.TYPE_INT_RGB);
        var g = image.createGraphics();
        try {
            g.setColor(new Color(236, 241, 254));
            g.fillRect(0, 0, 144, 48);
            g.setColor(new Color(165, 186, 221));
            for (int i = 0; i < 8; i++) {
                g.drawLine(0, RANDOM.nextInt(48), 143, RANDOM.nextInt(48));
            }
            g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
            g.setFont(new Font(Font.SANS_SERIF, Font.BOLD, 30));
            for (int i = 0; i < answer.length(); i++) {
                g.setColor(new Color(13, 35 + RANDOM.nextInt(60), 94 + RANDOM.nextInt(52)));
                int x = 10 + 26 * i;
                var original = g.getTransform();
                g.rotate((RANDOM.nextDouble() - 0.5) * 0.5, x + 10, 24);
                g.drawString(answer.substring(i, i + 1), x, 33 + RANDOM.nextInt(7));
                g.setTransform(original);
            }
        } finally {
            g.dispose();
        }
        var bytes = new ByteArrayOutputStream();
        try (var output = new MemoryCacheImageOutputStream(bytes)) {
            if (!ImageIO.write(image, "png", output)) {
                throw new IllegalStateException("图形校验不可用");
            }
        } catch (IOException e) {
            throw new IllegalStateException("图形校验不可用");
        }
        return Base64.getEncoder().encodeToString(bytes.toByteArray());
    }
}
