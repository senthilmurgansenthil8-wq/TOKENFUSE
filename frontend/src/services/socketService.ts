import { io, type Socket } from 'socket.io-client';
import { ENV_CONFIG } from './config';
import type { TelemetrySocketEvent } from '@/types/api';

type SocketStatusListener = (status: 'connected' | 'disconnected' | 'error') => void;
type EventListener = (event: TelemetrySocketEvent) => void;

class TelemetrySocketClient {
  private socket: Socket | null = null;

  connect(onStatus: SocketStatusListener, onEvent: EventListener): () => void {
    if (!ENV_CONFIG.enableSocket) {
      onStatus('disconnected');
      return () => {};
    }

    this.disconnect();

    this.socket = io(ENV_CONFIG.socketUrl, {
      transports: ['websocket', 'polling'],
      reconnectionAttempts: 5,
      reconnectionDelay: 2_500,
      timeout: 5_000,
    });

    this.socket.on('connect', () => onStatus('connected'));
    this.socket.on('disconnect', () => onStatus('disconnected'));
    this.socket.on('connect_error', () => onStatus('error'));

    const events: TelemetrySocketEvent['type'][] = [
      'metrics:tick',
      'alert:new',
      'loop:detected',
      'request:completed',
    ];

    events.forEach((eventName) => {
      this.socket?.on(eventName, (payload: unknown) => {
        onEvent({
          type: eventName,
          timestamp: new Date().toISOString(),
          payload,
        });
      });
    });

    return () => this.disconnect();
  }

  disconnect(): void {
    if (this.socket) {
      this.socket.removeAllListeners();
      this.socket.disconnect();
      this.socket = null;
    }
  }
}

export const telemetrySocket = new TelemetrySocketClient();
