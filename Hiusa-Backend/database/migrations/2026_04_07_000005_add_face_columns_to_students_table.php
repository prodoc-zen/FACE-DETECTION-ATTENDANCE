<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('students', function (Blueprint $table): void {
            if (! Schema::hasColumn('students', 'embeddings_json')) {
                $table->longText('embeddings_json')->nullable()->after('has_face_data');
            }
            if (! Schema::hasColumn('students', 'embedding_count')) {
                $table->unsignedSmallInteger('embedding_count')->default(0)->after('embeddings_json');
            }
        });
    }

    public function down(): void
    {
        Schema::table('students', function (Blueprint $table): void {
            $table->dropColumn(['embeddings_json', 'embedding_count']);
        });
    }
};
