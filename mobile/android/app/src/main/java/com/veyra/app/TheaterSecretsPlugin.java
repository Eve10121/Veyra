package com.veyra.app;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** 密文保留在离线页的 IndexedDB。原生层只处理调用方提供的内容，不提供按名称读取凭据的接口。 */
@CapacitorPlugin(name = "TheaterSecrets")
public class TheaterSecretsPlugin extends Plugin {
    private static final String STORE = "AndroidKeyStore";
    private static final String ALIAS = "com.veyra.app.theater.v1";

    private static synchronized SecretKey getKey(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance(STORE);
        store.load(null);
        SecretKey existing = (SecretKey) store.getKey(ALIAS, null);
        if (existing != null) return existing;
        if (!create) throw new IllegalStateException("Keystore key unavailable");
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE);
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build());
        return generator.generateKey();
    }

    private static byte[] context(PluginCall call) {
        String slot = call.getString("slot");
        if (!"main".equals(slot) && !"mvu".equals(slot)) throw new IllegalArgumentException();
        return (ALIAS + "." + slot).getBytes(StandardCharsets.UTF_8);
    }

    @PluginMethod
    public void seal(PluginCall call) {
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, getKey(true));
            cipher.updateAAD(context(call));
            byte[] encrypted = cipher.doFinal(call.getString("value").getBytes(StandardCharsets.UTF_8));
            JSObject result = new JSObject();
            result.put("iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP));
            result.put("ciphertext", Base64.encodeToString(encrypted, Base64.NO_WRAP));
            call.resolve(result);
        } catch (Exception ignored) {
            call.reject("无法加密剧场密钥");
        }
    }

    @PluginMethod
    public void open(PluginCall call) {
        try {
            byte[] iv = Base64.decode(call.getString("iv"), Base64.NO_WRAP);
            byte[] ciphertext = Base64.decode(call.getString("ciphertext"), Base64.NO_WRAP);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, getKey(false), new GCMParameterSpec(128, iv));
            cipher.updateAAD(context(call));
            JSObject result = new JSObject();
            result.put("value", new String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8));
            call.resolve(result);
        } catch (Exception ignored) {
            call.reject("无法读取剧场密钥，请重新设置");
        }
    }
}
