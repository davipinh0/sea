import React, { useEffect, useRef } from 'react';
import { ActivityIndicator, View } from 'react-native';
import { NavigationContainer } from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import * as SplashScreen from 'expo-splash-screen';
import { useAuth } from '../auth/AuthContext';
import { colors } from '../theme/styles';

SplashScreen.preventAutoHideAsync().catch(() => {});

import LoginScreen from '../screens/LoginScreen';
import HomeScreen from '../screens/HomeScreen';
import ChangePasswordScreen from '../screens/ChangePasswordScreen';
import ReceberScreen from '../screens/ReceberScreen';
import ArmazenarScreen from '../screens/ArmazenarScreen';
import RetiradaScreen from '../screens/RetiradaScreen';
import TransferirScreen from '../screens/TransferirScreen';
import EstoqueScreen from '../screens/EstoqueScreen';
import OrdensScreen from '../screens/OrdensScreen';
import NotificacoesScreen from '../screens/NotificacoesScreen';
import HistoricoScreen from '../screens/HistoricoScreen';
import AcessosScreen from '../screens/AcessosScreen';
import { onNotificationTap, registerDevice, startPolling } from '../notifications';
import AppLock from '../components/AppLock';
import LoginApproval from '../components/LoginApproval';

const Stack = createNativeStackNavigator();

const SCREEN_OPTIONS = { headerShown: false, animation: 'slide_from_right', animationDuration: 280 };

export default function AppNavigator() {
  const { user, isLoading, needsEnrollment } = useAuth();

  useEffect(() => {
    if (!isLoading) {
      SplashScreen.hideAsync().catch(() => {});
    }
  }, [isLoading]);

  const forced = !!user?.must_change_password;

  const navigation = useRef(null);
  const active = !!user && !forced;
  const secureLock = active && !needsEnrollment;
  useEffect(() => {
    if (active) registerDevice({ secureLock });
  }, [active, secureLock]);
  useEffect(() => {
    if (!active) return undefined;
    const stopPolling = startPolling();
    const stopTaps = onNotificationTap((screen) => {
      if (navigation.current?.isReady()) navigation.current.navigate(screen);
    });
    return () => { stopPolling(); stopTaps(); };
  }, [active]);

  if (isLoading) {
    return null;
  }

  return (
    <>
    <NavigationContainer ref={navigation}>
      <Stack.Navigator screenOptions={SCREEN_OPTIONS}>
        {user ? (
          forced ? (
            <Stack.Screen
              name="ChangePassword"
              component={ChangePasswordScreen}
              options={{ gestureEnabled: false, animation: 'fade' }}
            />
          ) : (
            <>
              <Stack.Screen name="Home" component={HomeScreen} />
              <Stack.Screen name="Receber" component={ReceberScreen} />
              <Stack.Screen name="Armazenar" component={ArmazenarScreen} />
              <Stack.Screen name="Retirada" component={RetiradaScreen} />
              <Stack.Screen name="Transferir" component={TransferirScreen} />
              <Stack.Screen name="Estoque" component={EstoqueScreen} />
              <Stack.Screen name="Ordens" component={OrdensScreen} />
              <Stack.Screen name="Notificacoes" component={NotificacoesScreen} />
              <Stack.Screen name="Historico" component={HistoricoScreen} />
              <Stack.Screen name="Acessos" component={AcessosScreen} options={{ animation: 'slide_from_bottom' }} />
            </>
          )
        ) : (
          <Stack.Screen name="Login" component={LoginScreen} options={{ animation: 'fade' }} />
        )}
      </Stack.Navigator>
    </NavigationContainer>
    <AppLock />
    <LoginApproval />
    </>
  );
}
