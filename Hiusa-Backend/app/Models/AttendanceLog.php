<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;

class AttendanceLog extends Model
{
    use HasFactory;

    protected $fillable = [
        'student_id',
        'student_name',
        'match_score',
        'captured_at',
    ];

    protected function casts(): array
    {
        return [
            'match_score' => 'float',
            'captured_at' => 'datetime',
        ];
    }
}
