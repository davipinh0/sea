import React, { useEffect, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, KeyboardAvoidingView, Platform, ScrollView } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useAuth } from '../auth/AuthContext';
import { biometricError } from '../auth/appLock';
import client from '../api/client';
import { approvalEndMessage } from '../utils/loginApproval';
import ServerDialog from '../components/ServerDialog';
import AppLogo from '../components/AppLogo';
import { Button } from '../components/ui';
import { colors, radii } from '../theme/styles';
import PasswordInput from '../components/PasswordInput';
import { LOGIN_METHOD_KEY, serverMessage } from '../utils/loginMethod';
import { getAuthItem } from '../auth/secureStorage';

const LAST_USER_KEY = 'sea_last_username';

export default function LoginScreen() {
  const { login, completeLogin, savedLoginUser, loginWithSavedPassword } = useAuth();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [showServer, setShowServer] = useState(false);
  const [waiting, setWaiting] = useState(null);

  const [savedUser, setSavedUser] = useState(null);

  const [adAvailable, setAdAvailable] = useState(false);
  const [method, setMethod] = useState('local');
  const cancelled = useRef(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const resp = await client.get('/api/auth/metodos', { keepSession: true });
        if (!active || !resp.data?.ad) return;
        setAdAvailable(true);
        const last = await getAuthItem(LOGIN_METHOD_KEY).catch(() => null);
        if (active) setMethod(last === 'local' ? 'local' : 'ad');
      } catch {

      }
    })();
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      const saved = await savedLoginUser().catch(() => null);
      if (!active) return;
      if (saved) {
        setSavedUser(saved);
        setUsername(saved);

        enterWithSaved();
        return;
      }
      const last = await AsyncStorage.getItem(LAST_USER_KEY).catch(() => null);
      if (active && last) setUsername(last);
    })();
    return () => { active = false; };
  }, []);

  function showError(err) {
    const written = serverMessage(err);
    if (written) {
      setError(written);
      setPassword('');
    } else if (err.approvalEnd) {
      setError(err.message);
      setPassword('');
    } else if (err.response?.status === 401) {
      setError('Usuário ou senha inválidos.');
      setPassword('');
    } else if (err.response?.status === 429) {
      setError('Muitas tentativas. Aguarde alguns minutos e tente de novo.');
    } else if (err.response?.status >= 500) {
      setError('O servidor do SEA está iniciando ou fora do ar. Tente de novo em instantes.');
    } else {
      setError('Sem conexão com o servidor. Confira o Wi-Fi; se continuar, peça a um administrador para conferir o endereço do servidor.');
    }
  }

  async function submit() {
    const user = username.trim();
    if (!user || !password) { setError('Informe o usuário e a senha.'); return; }
    setError('');
    setBusy(true);
    AsyncStorage.setItem(LAST_USER_KEY, user).catch(() => {});
    try {
      const result = await login(user, password, adAvailable ? method : 'local');
      if (result.approval) await waitForPhone(result.approval);
    } catch (err) {
      showError(err);
    } finally {
      setWaiting(null);
      setBusy(false);
    }
  }

  async function enterWithSaved() {
    setError('');
    setBusy(true);
    try {
      const result = await loginWithSavedPassword();
      if (result.biometric) {
        const message = biometricError(result.biometric);
        if (message) setError(message);
        return;
      }
      if (result.missing) {
        setSavedUser(null);
        return;
      }
      if (result.approval) await waitForPhone(result.approval);
    } catch (err) {
      if (err.response?.status === 401) {

        setSavedUser(null);
        setError('A senha mudou. Digite a senha nova; o login pela digital volta a funcionar depois.');
      } else {
        showError(err);
      }
    } finally {
      setWaiting(null);
      setBusy(false);
    }
  }

  async function waitForPhone(challenge) {
    cancelled.current = false;
    setWaiting(challenge.expires_in);
    const body = { challenge_id: challenge.challenge_id, poll_token: challenge.poll_token };
    for (;;) {
      if (cancelled.current) throw Object.assign(new Error('Login cancelado.'), { approvalEnd: true });
      let resp;
      try {
        resp = await client.post('/api/auth/login/aprovacao', body, { keepSession: true });
      } catch (err) {
        if (err.response) throw Object.assign(new Error(approvalEndMessage(err.response.status)), { approvalEnd: true });
        throw err;
      }
      if (resp.status === 200) {
        await completeLogin(resp.data);
        return;
      }
      setWaiting(resp.data?.expires_in ?? 0);
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  }

  return (
    <SafeAreaView style={styles.screen} edges={['top', 'bottom']}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <AppLogo />
          <Text style={styles.subtitle}>Sistema de Entrada e Armazenamento</Text>

          {adAvailable && (
            <View style={styles.methods} accessibilityRole="radiogroup">
              {[['ad', 'Conta da empresa'], ['local', 'Acesso local']].map(([key, label]) => (
                <TouchableOpacity key={key} onPress={() => { setMethod(key); setError(''); }}
                  style={[styles.method, method === key && styles.methodActive]}
                  accessibilityRole="radio" accessibilityState={{ checked: method === key }}>
                  <Text style={[styles.methodText, method === key && styles.methodTextActive]}>{label}</Text>
                </TouchableOpacity>
              ))}
            </View>
          )}
          <TextInput
            style={styles.input} value={username} onChangeText={setUsername}
            placeholder={adAvailable && method === 'ad' ? 'Usuário da rede' : 'Usuário ou e-mail'}
            placeholderTextColor={colors.textPlaceholder} autoCapitalize="none" autoCorrect={false}
            accessibilityLabel={adAvailable && method === 'ad' ? 'Usuário da rede' : 'Usuário ou e-mail'} returnKeyType="next"
          />
          <PasswordInput
            style={styles.input} value={password} onChangeText={setPassword} placeholder="Senha"
            placeholderTextColor={colors.textPlaceholder} accessibilityLabel="Senha"
            returnKeyType="go" onSubmitEditing={submit}
          />
          {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
          {waiting !== null ? (
            <View style={styles.waiting} accessibilityRole="alert">
              <Text style={styles.waitingTitle}>Confirme no seu celular cadastrado</Text>
              <Text style={styles.waitingText}>
                Este celular ainda não é o cadastrado na sua conta. Abra o app SEA no seu celular e confirme o login.
                Tempo restante: {waiting} s.
              </Text>
              <Button label="CANCELAR" secondary onPress={() => { cancelled.current = true; }} />
            </View>
          ) : (
            <>
              <Button label={busy ? 'ENTRANDO...' : 'ENTRAR'} onPress={submit} disabled={busy} />
              {savedUser ? (
                <View style={styles.savedLogin}>
                  <Button label="ENTRAR COM DIGITAL OU PIN" secondary onPress={enterWithSaved} disabled={busy} />
                </View>
              ) : null}
            </>
          )}

          <TouchableOpacity style={styles.serverLink} onPress={() => setShowServer(true)} accessibilityRole="button">
            <Text style={styles.serverLinkText}>Servidor (administrador)</Text>
          </TouchableOpacity>
        </ScrollView>
      </KeyboardAvoidingView>

      <ServerDialog visible={showServer} onClose={() => setShowServer(false)} onChanged={() => setError('')} />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  content: { flexGrow: 1, justifyContent: 'center', padding: 24 },
  subtitle: { fontSize: 14, color: colors.textSecondary, textAlign: 'center', marginTop: 4, marginBottom: 32 },
  input: {
    minHeight: 52, paddingHorizontal: 14, marginBottom: 12, fontSize: 16, color: colors.textPrimary,
    backgroundColor: colors.inputBg, borderWidth: 1.5, borderColor: colors.inputBorder, borderRadius: radii.input,
  },
  error: { fontSize: 14, color: colors.danger, marginBottom: 12 },
  methods: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  method: { flex: 1, paddingVertical: 10, borderRadius: radii.input, borderWidth: 1, borderColor: colors.border, alignItems: 'center' },
  methodActive: { borderColor: colors.accentRed, borderWidth: 2 },
  methodText: { fontSize: 14, color: colors.textSecondary },
  methodTextActive: { color: colors.textPrimary, fontWeight: '700' },
  waiting: { padding: 14, borderRadius: radii.card, borderWidth: 1, borderColor: colors.cardBorder, backgroundColor: colors.cardBg },
  waitingTitle: { fontSize: 16, fontWeight: '800', color: colors.textPrimary, marginBottom: 6 },
  waitingText: { fontSize: 14, color: colors.textSecondary, marginBottom: 12, lineHeight: 20 },
  savedLogin: { marginTop: 12 },
  serverLink: { marginTop: 28, alignSelf: 'center', padding: 8 },
  serverLinkText: { fontSize: 13, color: colors.textMuted, textDecorationLine: 'underline' },
});
