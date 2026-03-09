import 'package:flutter/material.dart';
import 'package:speech_to_text/speech_to_text.dart' as stt;

import 'api.dart';

/// HomeScreen provides a simple chat interface with a large push-to-talk button
/// centered on the screen. Speech is transcribed locally and sent as text to
/// the assistant endpoint.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final stt.SpeechToText _speech = stt.SpeechToText();
  bool _recording = false;
  final List<Map<String, String>> _messages = [];

  @override
  void initState() {
    super.initState();
    _startWakeListener();
  }

  Future<void> _toggleRecording() async {
    if (_recording) {
      await _speech.stop();
      setState(() => _recording = false);
      _startWakeListener();
    } else {
      await _listenForCommand();
    }
  }

  Future<void> _listenForCommand() async {
    if (await _speech.initialize()) {
      setState(() => _recording = true);
      _speech.listen(
        onResult: (res) async {
          if (!res.finalResult) {
            return;
          }
          final text = res.recognizedWords.trim();
          await _speech.stop();
          setState(() => _recording = false);
          if (text.isNotEmpty) {
            final response = await sendCommand(text);
            setState(() {
              _messages.add({'role': 'user', 'text': text});
              _messages.add({'role': 'jarvis', 'text': response['text'] as String});
            });
          }
          _startWakeListener();
        },
        listenMode: stt.ListenMode.dictation,
        partialResults: true,
      );
    }
  }

  Future<void> _startWakeListener() async {
    if (await _speech.initialize()) {
      _speech.listen(
        onResult: (res) {
          if (res.recognizedWords.toLowerCase().contains(WAKE_WORD.toLowerCase())) {
            _speech.stop();
            _listenForCommand();
          }
        },
        listenMode: stt.ListenMode.dictation,
        partialResults: true,
      );
    }
  }

  @override
  void dispose() {
    _speech.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF030712),
      body: SafeArea(
        child: Column(
          children: [
            Expanded(
              child: ListView.builder(
                padding: const EdgeInsets.all(16),
                itemCount: _messages.length,
                itemBuilder: (context, index) {
                  final msg = _messages[index];
                  final isUser = msg['role'] == 'user';
                  return Align(
                    alignment:
                        isUser ? Alignment.centerRight : Alignment.centerLeft,
                    child: Container(
                      margin: const EdgeInsets.symmetric(vertical: 4),
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: isUser
                            ? const Color(0xFF4338CA)
                            : const Color(0xFF111827),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Text(msg['text'] ?? '',
                          style: const TextStyle(color: Colors.white)),
                    ),
                  );
                },
              ),
            ),
            const SizedBox(height: 16),
            GestureDetector(
              onTap: _toggleRecording,
              child: Container(
                width: 120,
                height: 120,
                decoration: BoxDecoration(
                  color: _recording
                      ? const Color(0xFF4338CA)
                      : const Color(0xFF111827),
                  shape: BoxShape.circle,
                ),
                child: const Icon(Icons.mic, color: Colors.white, size: 48),
              ),
            ),
            const SizedBox(height: 16),
          ],
        ),
      ),
      bottomNavigationBar: BottomNavigationBar(
        backgroundColor: const Color(0xFF111827),
        selectedItemColor: const Color(0xFF4338CA),
        unselectedItemColor: Colors.white,
        items: const [
          BottomNavigationBarItem(icon: Icon(Icons.chat), label: 'Chat'),
          BottomNavigationBarItem(icon: Icon(Icons.book), label: 'Journal'),
        ],
      ),
    );
  }
}

