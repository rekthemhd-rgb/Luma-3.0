import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Base URL of the Jarvis backend.
///
/// Replace `127.0.0.1` with the IP address of the machine
/// running the server when testing on a physical device.
String serverBaseUrl = 'http://127.0.0.1:8000';
const String WAKE_WORD = 'Hey Jarvis';

final String sessionId = const Uuid().v4();

Future<void> initApi() async {
  final prefs = await SharedPreferences.getInstance();
  serverBaseUrl = prefs.getString('server_url') ?? serverBaseUrl;
}

/// Sends a text command to the assistant endpoint and returns the parsed JSON.
Future<Map<String, dynamic>> sendCommand(String text) async {
  final uri = Uri.parse('$serverBaseUrl/assistant/command');
  final response = await http.post(
    uri,
    headers: {'Content-Type': 'application/json'},
    body: jsonEncode({
      'text': text,
      'channel': 'voice',
      'push_to_talk': true,
    }),
  );
  if (response.statusCode == 200) {
    return jsonDecode(response.body) as Map<String, dynamic>;
  }
  throw HttpException('Request failed: ${response.statusCode}');
}
