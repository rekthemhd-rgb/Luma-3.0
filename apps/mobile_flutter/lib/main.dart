import 'package:flutter/material.dart';
import 'home_screen.dart';
import 'setup_screen.dart';
import 'api.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await initApi();
  final prefs = await SharedPreferences.getInstance();
  final paired = prefs.containsKey('server_url');
  runApp(JarvisApp(paired: paired));
}

class JarvisApp extends StatelessWidget {
  const JarvisApp({super.key, required this.paired});
  final bool paired;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Jarvis Mobile',
      theme: ThemeData.dark().copyWith(
        scaffoldBackgroundColor: const Color(0xFF030712),
        colorScheme: const ColorScheme.dark(primary: Color(0xFF4338CA)),
      ),
      home: paired ? const HomeScreen() : const SetupScreen(),
    );
  }
}
