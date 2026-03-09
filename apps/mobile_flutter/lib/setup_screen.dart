import 'package:flutter/material.dart';
import 'package:qr_code_scanner/qr_code_scanner.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:multicast_dns/multicast_dns.dart';

import 'api.dart';
import 'home_screen.dart';

/// SetupScreen guides the user through the initial pairing process. A QR code
/// containing the backend URL can be scanned; alternatively, the user can enter
/// the address manually.
class SetupScreen extends StatefulWidget {
  const SetupScreen({super.key});

  @override
  State<SetupScreen> createState() => _SetupScreenState();
}

class _SetupScreenState extends State<SetupScreen> {
  final GlobalKey qrKey = GlobalKey(debugLabel: 'QR');
  QRViewController? controller;
  String _manualUrl = '';

  @override
  void dispose() {
    controller?.dispose();
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    _discoverMdns();
  }

  Future<void> _discoverMdns() async {
    final client = MDnsClient();
    await client.start();
    try {
      await for (final PtrResourceRecord ptr in client.lookup<PtrResourceRecord>(
          ResourceRecordQuery.serverPointer('_jarvis._tcp.local'))) {
        final srv = await client
            .lookup<SrvResourceRecord>(ResourceRecordQuery.service(ptr.domainName))
            .first;
        final host = await client
            .lookup<IPAddressResourceRecord>(
                ResourceRecordQuery.addressIPv4(srv.target))
            .first;
        final url = 'http://${host.address.address}:${srv.port}';
        _saveAndContinue(url);
        break;
      }
    } catch (_) {
      // ignore failures
    } finally {
      client.stop();
    }
  }

  Future<void> _saveAndContinue(String url) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('server_url', url);
    await initApi();
    if (!mounted) return;
    Navigator.pushReplacement(
        context, MaterialPageRoute(builder: (_) => const HomeScreen()));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Jarvis einrichten')),
      body: Column(
        children: [
          Expanded(
            flex: 3,
            child: QRView(
              key: qrKey,
              onQRViewCreated: (ctrl) {
                controller = ctrl;
                ctrl.scannedDataStream.listen((scanData) {
                  final code = scanData.code;
                  if (code != null && code.startsWith('http')) {
                    controller?.pauseCamera();
                    _saveAndContinue(code);
                  }
                });
              },
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              children: [
                TextField(
                  decoration: const InputDecoration(labelText: 'Server URL'),
                  onChanged: (v) => _manualUrl = v,
                ),
                const SizedBox(height: 8),
                ElevatedButton(
                  onPressed: () {
                    if (_manualUrl.startsWith('http')) {
                      _saveAndContinue(_manualUrl);
                    }
                  },
                  child: const Text('Verbinden'),
                )
              ],
            ),
          )
        ],
      ),
    );
  }
}


