<?php

use App\Http\Controllers\AttendanceApiController;
use Illuminate\Support\Facades\Route;

Route::prefix('attendance')->group(function (): void {
    Route::get('/students', [AttendanceApiController::class, 'listStudents']);
    Route::get('/students/pending-face', [AttendanceApiController::class, 'listStudentsPendingFace']);
    Route::post('/students', [AttendanceApiController::class, 'createStudent']);
    Route::post('/students/{studentId}/enroll-face', [AttendanceApiController::class, 'enrollFace']);
    Route::delete('/students/{studentId}/face-data', [AttendanceApiController::class, 'clearFaceData']);

    Route::post('/detect', [AttendanceApiController::class, 'detectFace']);
    Route::post('/preview', [AttendanceApiController::class, 'previewAttendance']);
    Route::post('/preview-batch', [AttendanceApiController::class, 'previewAttendanceBatch']);
    Route::post('/confirm', [AttendanceApiController::class, 'confirmAttendance']);
    Route::get('/logs', [AttendanceApiController::class, 'listAttendanceLogs']);
});
