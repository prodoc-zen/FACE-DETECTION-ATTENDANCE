<?php

namespace App\Http\Controllers;

use App\Models\AttendanceLog;
use App\Models\Student;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\Http;

class AttendanceApiController extends Controller
{
    public function listStudents(Request $request): JsonResponse
    {
        $query = Student::query()->orderBy('student_name');

        if ($request->boolean('pending_face_only')) {
            $query->where('has_face_data', false);
        }

        return response()->json([
            'students' => $query->get(),
        ]);
    }

    public function listStudentsPendingFace(): JsonResponse
    {
        return response()->json([
            'students' => Student::query()
                ->where('has_face_data', false)
                ->orderBy('student_name')
                ->get(),
        ]);
    }

    public function createStudent(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'student_id' => ['required', 'string', 'max:64', 'unique:students,student_id'],
            'student_name' => ['required', 'string', 'max:255'],
            'course' => ['nullable', 'string', 'max:255'],
        ]);

        $student = Student::create([
            'student_id' => trim($validated['student_id']),
            'student_name' => trim($validated['student_name']),
            'course' => isset($validated['course']) ? trim($validated['course']) : null,
            'has_face_data' => false,
        ]);

        return response()->json([
            'status' => 'student_created',
            'student' => $student,
        ], 201);
    }

    public function enrollFace(Request $request, string $studentId): JsonResponse
    {
        $student = Student::find($studentId);
        if (! $student) {
            return response()->json(['message' => 'Student not found.'], 404);
        }

        $validated = $request->validate([
            'frames' => ['required', 'array', 'min:5'],
            'frames.*' => ['required', 'string'],
        ]);

        try {
            $response = Http::timeout(60)
                ->post($this->pythonUrl('/enroll/commit'), [
                    'student_id' => $student->student_id,
                    'student_name' => $student->student_name,
                    'frames' => $validated['frames'],
                ]);
        } catch (\Throwable $exception) {
            return response()->json([
                'message' => 'Python service is unreachable.',
                'python_error' => $exception->getMessage(),
            ], 503);
        }

        if (! $response->successful()) {
            return response()->json([
                'message' => 'Python enrollment failed.',
                'python_error' => $response->json() ?? $response->body(),
            ], 422);
        }

        $student->has_face_data = true;
        $student->save();

        return response()->json([
            'status' => 'face_enrolled',
            'student' => $student,
            'python' => $response->json(),
        ]);
    }

    public function clearFaceData(string $studentId): JsonResponse
    {
        $student = Student::find($studentId);
        if (! $student) {
            return response()->json(['message' => 'Student not found.'], 404);
        }

        Student::query()
            ->where('student_id', $studentId)
            ->update([
                'has_face_data' => false,
                'embeddings_json' => null,
                'embedding_count' => 0,
            ]);

        $student->refresh();

        return response()->json([
            'status' => 'face_data_cleared',
            'student' => $student,
        ]);
    }

    public function detectFace(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'image_b64' => ['required', 'string'],
        ]);

        try {
            $response = Http::timeout(5)
                ->post($this->pythonUrl('/detect'), [
                    'image_b64' => $validated['image_b64'],
                ]);
        } catch (\Throwable) {
            return response()->json(['face_detected' => false, 'hint' => 'Camera service unavailable.']);
        }

        return response()->json($response->json() ?? ['face_detected' => false, 'hint' => '']);
    }

    public function previewAttendanceBatch(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'frames' => ['required', 'array', 'min:3'],
            'frames.*' => ['required', 'string'],
            'match_threshold' => ['nullable', 'numeric', 'between:0,1'],
        ]);

        try {
            $response = Http::timeout(60)
                ->post($this->pythonUrl('/recognize-batch'), [
                    'frames' => $validated['frames'],
                    'match_threshold' => (float) ($validated['match_threshold'] ?? 0.8),
                ]);
        } catch (\Throwable $exception) {
            return response()->json([
                'message' => 'Python service is unreachable.',
                'python_error' => $exception->getMessage(),
            ], 503);
        }

        if (! $response->successful()) {
            return response()->json([
                'recognized' => false,
                'message' => 'Python recognition failed.',
                'python_error' => $response->json() ?? $response->body(),
            ], 422);
        }

        $result = $response->json();
        if (! ($result['recognized'] ?? false)) {
            return response()->json([
                'recognized' => false,
                'message' => 'No confident face match.',
                'python' => $result,
            ]);
        }

        $student = Student::find($result['student_id'] ?? '');
        if (! $student) {
            return response()->json([
                'recognized' => false,
                'message' => 'Face matched an unregistered student.',
                'python' => $result,
            ], 409);
        }

        $alreadyMarked = AttendanceLog::query()
            ->where('student_id', $student->student_id)
            ->whereDate('captured_at', now()->toDateString())
            ->exists();

        return response()->json([
            'recognized' => true,
            'already_marked_today' => $alreadyMarked,
            'student' => $student,
            'score' => $result['score'] ?? null,
            'votes' => $result['votes'] ?? null,
            'valid_frames' => $result['valid_frames'] ?? null,
            'vote_ratio' => $result['vote_ratio'] ?? null,
            'recognized_at' => $result['recognized_at'] ?? now()->toISOString(),
        ]);
    }

    public function previewAttendance(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'image_b64' => ['required', 'string'],
            'match_threshold' => ['nullable', 'numeric', 'between:0,1'],
        ]);

        try {
            $response = Http::timeout(30)
                ->post($this->pythonUrl('/recognize'), [
                    'image_b64' => $validated['image_b64'],
                    'match_threshold' => (float) ($validated['match_threshold'] ?? 0.72),
                ]);
        } catch (\Throwable $exception) {
            return response()->json([
                'message' => 'Python service is unreachable.',
                'python_error' => $exception->getMessage(),
            ], 503);
        }

        if (! $response->successful()) {
            return response()->json([
                'recognized' => false,
                'message' => 'Python recognition failed.',
                'python_error' => $response->json() ?? $response->body(),
            ], 422);
        }

        $result = $response->json();
        if (! ($result['recognized'] ?? false)) {
            return response()->json([
                'recognized' => false,
                'message' => 'No confident face match.',
                'python' => $result,
            ]);
        }

        $student = Student::find($result['student_id'] ?? '');
        if (! $student) {
            return response()->json([
                'recognized' => false,
                'message' => 'Face matched an unregistered student.',
                'python' => $result,
            ], 409);
        }

        $alreadyMarked = AttendanceLog::query()
            ->where('student_id', $student->student_id)
            ->whereDate('captured_at', now()->toDateString())
            ->exists();

        return response()->json([
            'recognized' => true,
            'already_marked_today' => $alreadyMarked,
            'student' => $student,
            'score' => $result['score'] ?? null,
            'recognized_at' => $result['recognized_at'] ?? now()->toISOString(),
        ]);
    }

    public function confirmAttendance(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'student_id' => ['required', 'string', 'max:64'],
            'score' => ['nullable', 'numeric'],
            'recognized_at' => ['nullable', 'string'],
        ]);

        $student = Student::find($validated['student_id']);
        if (! $student) {
            return response()->json(['message' => 'Student not found.'], 404);
        }

        $capturedAt = isset($validated['recognized_at'])
            ? Carbon::parse($validated['recognized_at'])
            : now();

        $log = AttendanceLog::create([
            'student_id' => $student->student_id,
            'student_name' => $student->student_name,
            'match_score' => isset($validated['score']) ? (float) $validated['score'] : null,
            'captured_at' => $capturedAt,
        ]);

        return response()->json([
            'status' => 'marked',
            'attendance' => $log,
            'student' => $student,
        ]);
    }

    public function listAttendanceLogs(Request $request): JsonResponse
    {
        $query = AttendanceLog::query()->orderByDesc('captured_at')->orderByDesc('id');

        if ($request->filled('date')) {
            $query->whereDate('captured_at', $request->string('date')->toString());
        }

        return response()->json([
            'attendance' => $query->limit(200)->get(),
        ]);
    }

    private function pythonUrl(string $path): string
    {
        $base = rtrim((string) config('services.python_api.url'), '/');

        return $base.'/'.ltrim($path, '/');
    }
}
