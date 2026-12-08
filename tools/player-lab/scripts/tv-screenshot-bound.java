import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Locale;
import javax.imageio.ImageIO;

/** Downscale a captured PNG only when needed, preserving its aspect ratio and PNG format. */
public final class TvScreenshotBound {
    private static final long MAX_INPUT_BYTES = 10L * 1024L * 1024L;
    private static final long MAX_PIXELS = 25_000_000L;
    private static final int MAX_ATTEMPTS = 12;

    private TvScreenshotBound() {}

    public static void main(String[] args) throws Exception {
        if (args.length != 4) {
            System.err.println("usage: tv-screenshot-bound.java INPUT.png OUTPUT.png MAX_BYTES METADATA.json");
            System.exit(2);
        }
        Path input = Path.of(args[0]);
        Path output = Path.of(args[1]);
        Path metadata = Path.of(args[3]);
        long limit = Long.parseLong(args[2]);
        if (limit < 1024 || limit > 4L * 1024L * 1024L) {
            writeMetadata(metadata, failure("oversize", "invalid_limit"));
            System.exit(2);
        }

        long inputBytes = Files.exists(input) ? Files.size(input) : 0L;
        if (inputBytes <= 0 || inputBytes > MAX_INPUT_BYTES) {
            writeMetadata(metadata, failure(inputBytes == 0 ? "missing" : "oversize", "input_size_limit"));
            System.exit(2);
        }

        BufferedImage original;
        try {
            original = ImageIO.read(input.toFile());
        } catch (IOException | RuntimeException error) {
            writeMetadata(metadata, failure("invalid", "png_decode_failed"));
            System.exit(2);
            return;
        }
        if (original == null || original.getWidth() <= 0 || original.getHeight() <= 0
                || (long) original.getWidth() * original.getHeight() > MAX_PIXELS) {
            writeMetadata(metadata, failure("invalid", "png_dimensions_invalid"));
            System.exit(2);
        }

        int originalWidth = original.getWidth();
        int originalHeight = original.getHeight();
        Files.createDirectories(output.toAbsolutePath().getParent());
        if (inputBytes <= limit) {
            Files.copy(input, output, StandardCopyOption.REPLACE_EXISTING);
            writeMetadata(metadata, success(inputBytes, inputBytes, originalWidth, originalHeight,
                    originalWidth, originalHeight, false));
            return;
        }

        double scale = 1.0;
        for (int attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
            scale *= 0.82;
            int width = Math.max(1, (int) Math.round(originalWidth * scale));
            int height = Math.max(1, (int) Math.round(originalHeight * scale));
            if (width < 320 || height < 180) break;

            int imageType = original.getColorModel().hasAlpha()
                    ? BufferedImage.TYPE_INT_ARGB : BufferedImage.TYPE_INT_RGB;
            BufferedImage resized = new BufferedImage(width, height, imageType);
            Graphics2D graphics = resized.createGraphics();
            graphics.setRenderingHint(RenderingHints.KEY_INTERPOLATION,
                    RenderingHints.VALUE_INTERPOLATION_BICUBIC);
            graphics.setRenderingHint(RenderingHints.KEY_RENDERING,
                    RenderingHints.VALUE_RENDER_QUALITY);
            graphics.setRenderingHint(RenderingHints.KEY_ANTIALIASING,
                    RenderingHints.VALUE_ANTIALIAS_ON);
            graphics.drawImage(original, 0, 0, width, height, null);
            graphics.dispose();

            Path temporary = Files.createTempFile(output.toAbsolutePath().getParent(),
                    ".tv-screenshot-", ".png");
            try {
                if (!ImageIO.write(resized, "png", temporary.toFile())) {
                    writeMetadata(metadata, failure("invalid", "png_encoder_unavailable"));
                    System.exit(2);
                }
                long outputBytes = Files.size(temporary);
                if (outputBytes <= limit) {
                    Files.move(temporary, output, StandardCopyOption.REPLACE_EXISTING,
                            StandardCopyOption.ATOMIC_MOVE);
                    writeMetadata(metadata, success(inputBytes, outputBytes, originalWidth,
                            originalHeight, width, height, true));
                    return;
                }
            } finally {
                Files.deleteIfExists(temporary);
            }
        }

        Files.deleteIfExists(output);
        writeMetadata(metadata, failure("oversize", "could_not_fit_within_limit"));
        System.exit(2);
    }

    private static String success(long inputBytes, long outputBytes, int originalWidth,
            int originalHeight, int width, int height, boolean downscaled) {
        return String.format(Locale.ROOT,
                "{\"status\":\"captured\",\"format\":\"PNG\",\"input_bytes\":%d,"
                        + "\"stored_bytes\":%d,\"original_width\":%d,\"original_height\":%d,"
                        + "\"stored_width\":%d,\"stored_height\":%d,\"downscaled\":%s}\n",
                inputBytes, outputBytes, originalWidth, originalHeight, width, height, downscaled);
    }

    private static String failure(String status, String reason) {
        return "{\"status\":\"" + status + "\",\"format\":\"PNG\",\"reason\":\""
                + reason + "\",\"input_bytes\":null,\"stored_bytes\":null,"
                + "\"original_width\":null,\"original_height\":null,\"stored_width\":null,"
                + "\"stored_height\":null,\"downscaled\":false}\n";
    }

    private static void writeMetadata(Path path, String json) throws IOException {
        Files.createDirectories(path.toAbsolutePath().getParent());
        Files.writeString(path, json, StandardCharsets.UTF_8);
    }
}
